
DELETE_ATTACHMENT_STR_PREFIX = 'Delete attachment'
DELETE_PROJECT_STR_PREFIX = 'Delete project'
DELETE_USER_STR_PREFIX = 'Delete user’s'

# Cache key of the last `ExceededLimitCounter.id` handled by
# `schedule_auto_attachment_cleanup_for_users()`, the next run starts after it
AUTO_DELETE_CURSOR_KEY = 'schedule_auto_attachment_cleanup_for_users:cursor'

# Cache key of a trash purger slot. A purger holds a lock on this key while it
# runs, and `index` goes from 0 to `TRASH_BIN_PURGER_SLOTS - 1`
PURGER_SLOT_KEY = 'trash_bin:purger_slot:{index}'

# Matches `SoftTimeLimitExceeded` too. The object is only too big to be deleted
# in one run (every attempt deletes a bit more of it) so these failures do not
# consume the automatic restart budget
TIME_LIMIT_FAILURE_PATTERNS = ('TimeLimitExceeded',)

# Failures matching one of these patterns are caused by the infrastructure, not
# by the data being deleted, and are therefore considered retryable
RETRYABLE_FAILURE_PATTERNS = (
    # The task was killed without any traceback (OOMKilled, failed probes, etc.)
    'Worker exited prematurely',
    # MongoDB was unreachable, e.g.: `ServerSelectionTimeoutError`
    'connectTimeoutMS',
    # PostgreSQL picked this task as the victim of a deadlock
    'deadlock detected',
    *TIME_LIMIT_FAILURE_PATTERNS,
)
