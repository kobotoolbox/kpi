import json
import os
import subprocess
import tempfile
from unittest import skipUnless
from unittest.mock import patch

import pytest
from django.test import SimpleTestCase

from kpi.exceptions import FFMpegException
from kpi.utils.ffmpeg import (
    FFMPEG_BINARY,
    Silence,
    convert_and_detect_silences,
    convert_to_flac,
    cut_audio,
    decode_args,
    detect_silences,
    parse_silences,
    probe_duration,
    run_ffmpeg,
    silencedetect_args,
)

# Captured from `ffmpeg -i <file> -ac 1 -vn -af silencedetect=noise=-30dB:d=0.5
# -f null -`. ffmpeg interleaves the filter's lines with its own progress
# output, which is why one of them does not start at the beginning of a line
SILENCEDETECT_STDERR = (
    '  Duration: 00:00:06.00, start: 0.000000, bitrate: 342 kb/s\n'
    'size=       0kB time=00:00:00.00 bitrate=N/A speed=   0x    '
    '[silencedetect @ 0x64dcbec139c0] silence_start: 2\n'
    '[silencedetect @ 0x64dcbec139c0] silence_end: 3.50002 | '
    'silence_duration: 1.50002\n'
)


def build_sample(path: str) -> float:
    """
    Write a 6 second audio file to `path`: a tone, 1.5 seconds of silence from
    2.0 to 3.5, then another tone. Returns its duration.

    Built from three inputs rather than one expression because a comma inside
    a filter argument would be read as the start of the next filter.
    """

    # Each ffmpeg flag is kept on one line with the value it belongs to, which
    # black would otherwise split into one string per line
    # fmt: off
    run_ffmpeg([
        '-f', 'lavfi', '-i', 'sine=frequency=1000:duration=2',
        '-f', 'lavfi', '-i', 'anullsrc=duration=1.5',
        '-f', 'lavfi', '-i', 'sine=frequency=1000:duration=2.5',
        '-filter_complex', '[0:a][1:a][2:a]concat=n=3:v=0:a=1[out]',
        '-map', '[out]',
        '-y', path,
    ])
    # fmt: on

    return 6.0


class SilenceTestCase(SimpleTestCase):

    def test_duration_and_midpoint(self):
        silence = Silence(start=10.0, end=12.5)
        assert silence.duration == 2.5
        assert silence.midpoint == 11.25


class FFMpegArgumentsTestCase(SimpleTestCase):

    def test_decode_args_read_one_audio_stream(self):
        assert decode_args('/tmp/recording.mp3') == [
            '-i',
            '/tmp/recording.mp3',
            '-ac',
            '1',
            '-vn',
        ]

    def test_silencedetect_args_downmix_to_mono_first(self):
        assert silencedetect_args(-25, 0.5) == [
            '-af',
            'aformat=channel_layouts=mono,silencedetect=noise=-25dB:d=0.5',
        ]

    def test_cut_audio_never_sends_ffmpeg_scientific_notation(self):
        """
        `str(0.00001)` is `1e-05`, which ffmpeg does not read as a time
        """

        with patch('kpi.utils.ffmpeg.run_ffmpeg') as run:
            cut_audio('/tmp/source.flac', 0.00001, 3300.5, '/tmp/chunk.flac')

        args = run.call_args.args[0]
        assert args[:4] == ['-ss', '0.000010', '-to', '3300.500000']


class ParseSilencesTestCase(SimpleTestCase):

    def test_parse_captured_output(self):
        silences = parse_silences(SILENCEDETECT_STDERR, duration=6.0)
        assert silences == [Silence(start=2.0, end=3.50002)]

    def test_no_silence_reported(self):
        assert parse_silences('', duration=6.0) == []

    def test_several_silences_keep_their_order(self):
        stderr = (
            'silence_start: 1.5\nsilence_end: 2.5\n'
            'silence_start: 7.0\nsilence_end: 9.25\n'
        )
        assert parse_silences(stderr, duration=20.0) == [
            Silence(start=1.5, end=2.5),
            Silence(start=7.0, end=9.25),
        ]

    def test_run_left_open_is_closed_at_the_end_of_the_file(self):
        stderr = 'silence_start: 1.5\nsilence_end: 2.5\nsilence_start: 7.0\n'
        assert parse_silences(stderr, duration=9.0) == [
            Silence(start=1.5, end=2.5),
            Silence(start=7.0, end=9.0),
        ]

    def test_run_starting_past_the_end_of_the_file_is_dropped(self):
        assert parse_silences('silence_start: 12.0\n', duration=9.0) == []

    def test_timestamps_in_scientific_notation(self):
        """
        ffmpeg prints these with `%g`, so a run beginning one sample into a
        44.1 kHz file is reported as `2.26757e-05` rather than `0.0000227`.
        Read as `2.26757` it would start after it ended and be dropped
        """

        stderr = (
            'silence_start: 2.26757e-05\n'
            'silence_end: 2 | silence_duration: 1.99998\n'
        )
        assert parse_silences(stderr, duration=2.0) == [
            Silence(start=2.26757e-05, end=2.0)
        ]


@skipUnless(os.path.exists(FFMPEG_BINARY), f'{FFMPEG_BINARY} is not installed')
class RunFFMpegTestCase(SimpleTestCase):

    def test_failure_raises(self):
        with pytest.raises(FFMpegException):
            run_ffmpeg(['-i', '/nonexistent/recording.mp3', '-f', 'null', '-'])

    def test_the_presigned_url_is_kept_out_of_the_log(self):
        """
        ffmpeg quotes the input it was given back in its error lines, and in
        production that input is a presigned URL. The log line goes to Sentry
        as an event too, where the URL would still be valid
        """

        url = (
            'http://127.0.0.1:1/kobo/recording.m4a'
            '?X-Amz-Credential=AKIAEXAMPLE&X-Amz-Signature=deadbeefcafe'
        )

        with patch('kpi.utils.ffmpeg.logging') as logger:
            with pytest.raises(FFMpegException):
                run_ffmpeg(['-i', url, '-f', 'null', '-'])

        logged = logger.error.call_args.args[-1]
        assert 'deadbeefcafe' not in logged
        assert 'X-Amz' not in logged
        assert '?[redacted]' in logged
        # Which file failed, and why, still has to reach the log
        assert 'recording.m4a' in logged
        assert 'Connection refused' in logged

    def test_the_ffmpeg_build_configuration_is_kept_out_of_the_log(self):
        """
        `-hide_banner` drops a screenful of build flags that says nothing
        about the file that failed
        """

        with patch('kpi.utils.ffmpeg.logging') as logger:
            with pytest.raises(FFMpegException):
                run_ffmpeg(['-i', '/nonexistent/recording.mp3', '-f', 'null', '-'])

        logged = logger.error.call_args.args[-1]
        assert 'configuration:' not in logged
        assert '--enable-' not in logged
        # Decoded, so the lines read as lines rather than one `b'...'` blob
        assert not logged.startswith("b'")
        assert '/nonexistent/recording.mp3' in logged

    def test_detect_silences_finds_the_quiet_run(self):
        """
        Run the real command against real audio, so that the arguments we send
        ffmpeg are checked and not only the parsing of what it answers
        """

        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'sample.flac')
            duration = build_sample(path)

            silences = detect_silences(
                path, duration, threshold_db=-30, min_duration=0.5
            )

        assert len(silences) == 1
        assert silences[0].start == pytest.approx(2.0, abs=0.1)
        assert silences[0].end == pytest.approx(3.5, abs=0.1)

    def test_detect_silences_hears_a_pause_only_the_mono_mix_has(self):
        """
        A stereo file whose channels are out of phase cancels to silence once
        mixed to mono, which is the signal the transcription service gets.
        `silencedetect` only calls a moment silent while every channel is
        below the threshold, so without the downmix in its own filter chain it
        reports nothing here
        """

        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'out_of_phase.wav')
            # fmt: off
            run_ffmpeg([
                '-f', 'lavfi',
                '-i', 'aevalsrc=exprs=sin(2*PI*1000*t)|-sin(2*PI*1000*t)'
                      ':s=44100:d=5',
                '-y', path,
            ])
            # fmt: on

            silences = detect_silences(path, 5.0, threshold_db=-30, min_duration=0.5)

        assert len(silences) == 1
        assert silences[0].duration == pytest.approx(5.0, abs=0.1)

    def test_detect_silences_gives_up_at_the_timeout(self):
        """
        Detection can read a presigned URL, so storage going slow must not
        hold the Celery worker for ever
        """

        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'sample.flac')
            duration = build_sample(path)

            with pytest.raises(FFMpegException):
                detect_silences(
                    path,
                    duration,
                    threshold_db=-30,
                    min_duration=0.5,
                    timeout=0.001,
                )

    def test_detect_silences_ignores_runs_under_the_minimum_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'sample.flac')
            duration = build_sample(path)

            silences = detect_silences(
                path, duration, threshold_db=-30, min_duration=2.0
            )

        assert silences == []

    def test_convert_and_detect_silences_writes_the_flac_and_hears_the_pause(self):
        """
        The conversion and the detection share one decode pass, and report the
        same pauses as a detection-only pass would
        """

        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, 'sample.wav')
            output = os.path.join(directory, 'converted.flac')
            duration = build_sample(source)

            silences, converted_duration = convert_and_detect_silences(
                source, output, threshold_db=-30, min_duration=0.5
            )

            assert converted_duration == pytest.approx(duration, abs=0.01)
            assert probe_duration(output) == pytest.approx(duration, abs=0.01)
            assert silences == detect_silences(
                source, duration, threshold_db=-30, min_duration=0.5
            )

    def test_convert_to_flac_writes_a_mono_flac_and_returns_its_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, 'stereo.wav')
            output = os.path.join(directory, 'converted.flac')
            # fmt: off
            run_ffmpeg([
                '-f', 'lavfi',
                '-i', 'aevalsrc=exprs=sin(2*PI*440*t)|sin(2*PI*880*t):s=44100:d=3',
                '-y', source,
            ])
            # fmt: on

            duration = convert_to_flac(source, output)

            stream = json.loads(
                subprocess.run(
                    # fmt: off
                    [
                        'ffprobe', '-v', 'error',
                        '-show_entries', 'stream=codec_name,channels',
                        '-of', 'json', output,
                    ],
                    # fmt: on
                    capture_output=True,
                    check=True,
                    text=True,
                ).stdout
            )['streams'][0]

        assert duration == pytest.approx(3.0, abs=0.01)
        assert stream == {'codec_name': 'flac', 'channels': 1}

    def test_convert_to_flac_gives_up_at_the_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, 'sample.flac')
            build_sample(source)

            with pytest.raises(FFMpegException):
                convert_to_flac(
                    source, os.path.join(directory, 'out.flac'), timeout=0.001
                )

    def test_cut_audio_headers_state_the_length_of_each_chunk(self):
        """
        Each chunk's FLAC header must state its own length. With `-c copy` it
        would state the length of the whole file it was cut from
        """

        with tempfile.TemporaryDirectory() as directory:
            source = os.path.join(directory, 'sample.flac')
            duration = build_sample(source)
            bounds = [(0.0, 2.75), (2.75, duration)]

            lengths = []
            for index, (start, end) in enumerate(bounds):
                chunk = os.path.join(directory, f'chunk_{index}.flac')
                cut_audio(source, start, end, chunk)
                lengths.append(probe_duration(chunk))

        assert lengths == [
            pytest.approx(2.75, abs=0.01),
            pytest.approx(duration - 2.75, abs=0.01),
        ]
        # No audio lost or doubled at the cut
        assert sum(lengths) == pytest.approx(duration, abs=0.01)

    def test_probe_duration_reads_a_local_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'sample.flac')
            duration = build_sample(path)

            assert probe_duration(path) == pytest.approx(duration, abs=0.01)

    def test_probe_duration_keeps_a_presigned_url_out_of_the_log(self):
        """
        `label` names the file in the log, because the path may be a presigned
        URL whose signature would still be valid in Sentry
        """

        url = 'http://127.0.0.1:1/recording.mp3?X-Amz-Signature=deadbeefcafe'

        with patch('kpi.utils.ffmpeg.logging') as logger:
            assert probe_duration(url, 'recording.mp3') is None

        logged = ' '.join(map(str, logger.info.call_args.args))
        assert 'recording.mp3' in logged
        assert 'deadbeefcafe' not in logged
