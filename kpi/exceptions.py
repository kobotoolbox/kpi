# coding: utf-8
from smtplib import SMTPException

from django.conf import settings
from django.utils.translation import gettext_lazy as t
from rest_framework import exceptions, status
from rest_framework.exceptions import APIException


class AbstractMethodError(NotImplementedError):

    def __init__(self, *args, **kwargs):
        super().__init__(
            'This method should be implemented in subclasses', *args, **kwargs
        )


class AbstractPropertyError(NotImplementedError):

    def __init__(self, *args, **kwargs):
        super().__init__(
            'This property should be implemented in subclasses', *args, **kwargs
        )


class AssetAdjustContentError(Exception):
    pass


class AttachmentNotFoundException(Exception):
    pass


class AttachmentUidMismatchException(Exception):
    pass


class BadAssetTypeException(Exception):
    pass


class BadContentTypeException(Exception):
    pass


class BadFormatException(Exception):
    pass


class BadPermissionsException(Exception):
    pass


class BulkUpdateSubmissionsClientException(exceptions.ValidationError):
    # This is message should be overridden with something more specific
    default_detail = t('Invalid payload for bulk updating of submissions')
    default_code = 'bulk_update_submissions_client_error'


class ConcurrentExportException(Exception):
    pass


class DeploymentDataException(Exception):

    def __init__(self, *args, **kwargs):
        super().__init__(
            'Cannot alter `_deployment_data` directly', *args, **kwargs
        )


class DeploymentNotFound(Exception):

    def __init__(
        self, message=t('Must call `asset.connect_deployment()` first')
    ):
        super().__init__(message)


class DuplicateNameException(Exception):
    pass


class FFMpegException(Exception):
    pass


class ImportAssetException(Exception):
    pass


class InvalidPasswordAPIException(exceptions.APIException):
    status_code = status.HTTP_403_FORBIDDEN
    default_detail = t(
        'Your access is restricted. Please reclaim your access by '
        'changing your password at '
        '##koboform_url##/accounts/password/reset/.'
    ).replace('##koboform_url##', settings.KOBOFORM_URL)
    default_code = 'invalid_password'


class InvalidSearchException(exceptions.APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = t('Invalid search. Please try again')
    default_code = 'invalid_search'


class InvalidXFormException(Exception):
    def __init__(self, message=t('Deployment links to an unexpected KoboCAT XForm')):
        super().__init__(message)


class InvalidXPathException(Exception):
    pass


class KobocatCommunicationError(Exception):

    def __init__(
        self, message='Could not communicate with KoBoCAT', *args, **kwargs
    ):
        super().__init__(message, *args, **kwargs)


class KobocatDeploymentException(exceptions.APIException):
    def __init__(self, *args, **kwargs):
        if 'response' in kwargs:
            self.response = kwargs.pop('response')
        super().__init__(*args, **kwargs)

    @property
    def invalid_form_id(self):
        # We recognize certain KC API responses as indications of an
        # invalid form id:
        invalid_form_id_responses = (
            'Form with this id or SMS-keyword already exists.',
            'In strict mode, the XForm ID must be a valid slug and '
            'contain no spaces.',
        )
        return self.detail in invalid_form_id_responses


class KobocatDuplicateSubmissionException(exceptions.APIException):
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    default_detail = t('An error occurred trying to duplicate the submission')
    default_code = 'submission_duplication_error'


class KobocatProfileException(Exception):
    pass


class MailerError(Exception):
    """
    A message could not be sent
    """


class MailerProviderThrottledError(MailerError):
    """
    The provider's response matched a catalogued throttling/quota signature
    """


class MailerProviderQuotaExhaustedError(MailerProviderThrottledError):
    """
    The provider is refusing until a quota resets. Not worth retrying today.
    """


class MailerProviderRateThrottledError(MailerProviderThrottledError):
    """
    The provider is asking us to slow down, unlike a hard quota.

    Should be rare in practice: `MassEmailSender.send_day_emails()` already
    paces sends against a per-second budget kept under the provider's real
    limit, so the provider itself shouldn't need to say "slow down" except
    for unaccounted-for traffic sharing the same account (e.g. transactional
    email) or a misconfigured `MASS_EMAIL_THROTTLE_PER_SECOND`.

    TODO(DEV-2693): currently handled exactly like
    `MailerProviderQuotaExhaustedError`, which defeats the point of having
    two separate exceptions. Needs a real, non-blocking cooldown.
    """


class MailerConnectionSessionLimitError(MailerError):
    """
    The provider closed the connection after hitting its per-session
    message cap.

    Not account-wide like a rate/quota throttle: the connection is already
    reconnected by the time this is raised (see `Mailer._send_single()`),
    so the caller should skip this one record and keep going, not stop the
    whole run.
    """


class MissingXFormException(Exception):
    # Not translated on purpose: only stored as an ops diagnostic and grepped
    def __init__(
        self, message='Deployment links to a KoboCAT XForm that no longer exists'
    ):
        super().__init__(message)


class NotSupportedFormatException(Exception):
    pass


class OpenAPIComponentRefNotFoundError(Exception):
    """
    Exception raised when OpenAPI component reference cannot be found.
    """

    pass


class OpenAPIRequiredParameterError(Exception):
    pass


class ObjectDeploymentDoesNotExist(exceptions.APIException):
    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = t('The specified object has not been deployed')
    default_code = 'deployment_does_not_exist'


class PairedDataException(Exception):
    pass


class QueryParserBadSyntax(InvalidSearchException):
    default_detail = t('Bad syntax')
    default_code = 'query_parser_bad_syntax'


class QueryParserNotSupportedFieldLookup(InvalidSearchException):
    default_detail = t('Not supported field lookup')
    default_code = 'not_supported_field_lookup'


class QueryParserTooManyRelationalFilters(InvalidSearchException):
    default_detail = t('Too many relational filters in the search query')
    default_code = 'query_parser_too_many_relational_filters'


class ReadOnlyModelError(Exception):

    def __init__(self, msg='This model is read only', *args, **kwargs):
        super().__init__(msg, *args, **kwargs)


class RetryAfterAPIException(APIException):
    default_code = 'retry_after'
    default_detail = 'Please try again later.'
    status_code = 429

    def __init__(self, detail=None, retry_after=60):
        if detail is None:
            detail = self.default_detail
        self.retry_after = retry_after
        super().__init__(detail)


class SMTPOAuthTokenError(SMTPException):
    """
    The identity provider did not issue an access token for SMTP XOAUTH2

    Inherits from `SMTPException` so it is handled like any other failure
    to authenticate with the SMTP server, e.g. by Django's `fail_silently`.
    """


class SearchQueryTooShortException(InvalidSearchException):
    default_detail = t('Your query is too short')
    default_code = 'query_too_short'


class SourceFileMissingError(Exception):
    """
    Raised by `ExtendedFieldFile.move()` when the source object no longer
    exists (S3 NoSuchKey/404 or local FileNotFoundError).
    """

    pass


class SubmissionIntegrityError(Exception):
    pass


class SubmissionNotFoundException(Exception):
    pass


class UsageLimitExceededException(exceptions.APIException):
    status_code = status.HTTP_402_PAYMENT_REQUIRED
    default_detail = t('The owner of this asset has exeeded their usage limit')
    default_code = 'usage_limit_exceeded'


class XPathNotFoundException(Exception):
    pass


class XlsFormatException(Exception):
    pass
