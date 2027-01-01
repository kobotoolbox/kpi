import '#/components/common/audioPlayer.scss'

import React from 'react'

import bem, { makeBem } from '#/bem'
import Alert from '#/components/common/alert'
import Button from '#/components/common/button'
import KoboRange from '#/components/common/koboRange'
import LoadingSpinner from '#/components/common/loadingSpinner'
import Icon from './icon'

bem.AudioPlayer = makeBem(null, 'audio-player')
bem.AudioPlayer__name = makeBem(bem.AudioPlayer, 'name', 'header')
bem.AudioPlayer__nameIcon = makeBem(bem.AudioPlayer, 'name-icon')
bem.AudioPlayer__controls = makeBem(bem.AudioPlayer, 'controls', 'div')
bem.AudioPlayer__progress = makeBem(bem.AudioPlayer, 'progress', 'div')
bem.AudioPlayer__time = makeBem(bem.AudioPlayer, 'time', 'div')
bem.AudioPlayer__timeCurrent = makeBem(bem.AudioPlayer, 'time-current', 'span')
bem.AudioPlayer__timeTotal = makeBem(bem.AudioPlayer, 'time-total', 'span')
bem.AudioPlayer__seek = makeBem(bem.AudioPlayer, 'seek', 'div')

interface AudioPlayerProps {
  /** Pass it to show a filename above the player. */
  filename?: string
  mediaURL: string
  rightHeaderSection?: React.ReactNode
}

interface AudioPlayerState {
  isLoading: boolean
  isPlaying: boolean
  isBroken?: boolean
  currentTime: number
  totalTime: number
}

/** Custom audio player for viewing audio submissions in data table */
class AudioPlayer extends React.Component<AudioPlayerProps, AudioPlayerState> {
  audioInterface: HTMLAudioElement = new Audio()
  private onAudioLoadedBound = this.onAudioLoaded.bind(this)
  private onAudioErrorBound = this.onAudioError.bind(this)
  private onAudioTimeUpdatedBound = this.onAudioTimeUpdated.bind(this)

  constructor(props: AudioPlayerProps) {
    super(props)

    this.state = {
      isLoading: true,
      isPlaying: false,
      currentTime: 0,
      totalTime: 0,
    }
  }

  componentDidMount() {
    this.loadAudio(this.props.mediaURL)
  }

  componentDidUpdate(prevProps: AudioPlayerProps) {
    // Reload audio if the media URL has changed
    if (prevProps.mediaURL !== this.props.mediaURL) {
      this.loadAudio(this.props.mediaURL)
    }
  }

  componentWillUnmount() {
    this.cleanupAudio()
  }

  private loadAudio(mediaURL: string) {
    // Clean up existing audio if any
    this.cleanupAudio()

    // Reset state to loading
    this.setState({
      isLoading: true,
      isPlaying: false,
      isBroken: false,
      currentTime: 0,
      totalTime: 0,
    })

    // Prepare new audio
    this.audioInterface = new Audio(mediaURL)

    // Set up listeners for audio component
    this.audioInterface.addEventListener('loadedmetadata', this.onAudioLoadedBound)
    this.audioInterface.addEventListener('error', this.onAudioErrorBound)
    this.audioInterface.addEventListener('timeupdate', this.onAudioTimeUpdatedBound)
  }

  /** Clean up audio element and remove listeners */
  private cleanupAudio() {
    // Pausing makes it subject to garbage collection
    this.audioInterface.pause()

    this.audioInterface.removeEventListener('loadedmetadata', this.onAudioLoadedBound)
    this.audioInterface.removeEventListener('error', this.onAudioErrorBound)
    this.audioInterface.removeEventListener('timeupdate', this.onAudioTimeUpdatedBound)
  }

  /** Cleans up the file name to include just the name withouth path. */
  get name() {
    return this.props.filename?.split('/').pop()
  }

  onAudioError() {
    this.setState({
      isLoading: false,
      isBroken: true,
    })
  }

  onAudioLoaded() {
    this.setState({
      isLoading: false,
      totalTime: this.audioInterface.duration,
    })
  }

  onAudioTimeUpdated() {
    // Pause the player when it reaches the end
    if (this.audioInterface.currentTime === this.state.totalTime && this.state.isPlaying) {
      this.onPlayStatusChange()
    }

    this.setState({ currentTime: this.audioInterface.currentTime })
  }

  onPlayStatusChange() {
    if (this.state.isPlaying) {
      this.audioInterface.pause()
    } else {
      this.audioInterface.play()
    }

    this.setState({
      isPlaying: !this.state.isPlaying,
    })
  }

  onSeekChange(newTime: string) {
    this.audioInterface.currentTime = Number.parseInt(newTime)

    this.setState({
      currentTime: Number.parseInt(newTime),
    })
  }

  renderPlayer() {
    return (
      <React.Fragment>
        {this.name !== undefined && (
          <bem.AudioPlayer__name>
            <bem.AudioPlayer__nameIcon>
              <Icon name='file-audio' size='m' />
            </bem.AudioPlayer__nameIcon>
            <label title={this.name}>{this.name}</label>

            {this.props.rightHeaderSection && (
              <div className='audio-player__name__right-section'>{this.props.rightHeaderSection}</div>
            )}
          </bem.AudioPlayer__name>
        )}
        <bem.AudioPlayer__controls>
          <Button
            type='text'
            startIcon={this.state.isPlaying ? 'pause' : 'caret-right'}
            size='l'
            tooltip={this.state.isPlaying ? t('Pause audio') : t('Play audio')}
            onClick={this.onPlayStatusChange.bind(this)}
          />
        </bem.AudioPlayer__controls>

        <KoboRange
          max={this.state.totalTime}
          value={this.state.currentTime}
          isTime
          onChange={this.onSeekChange.bind(this)}
        />
      </React.Fragment>
    )
  }

  render() {
    return (
      <bem.AudioPlayer>
        {this.state.isLoading && <LoadingSpinner />}
        {!this.state.isLoading && this.state.isBroken && (
          <Alert type='error' mt='xl' mb='xl' w='100%'>
            {t('Could not load media file')}
          </Alert>
        )}
        {!this.state.isLoading && !this.state.isBroken && this.renderPlayer()}
      </bem.AudioPlayer>
    )
  }
}

export default AudioPlayer
