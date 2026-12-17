# flake8: noqa: E501, Q000
from django.apps import apps
from django.core.checks import Error
from django.db import connections
from django.db.utils import OperationalError, ProgrammingError


class PrerequisiteMigrationChecker:
    """
    Prevents startup when a required prerequisite migration has not been
    applied.

    Instances upgrading from a release older than 2.025.37 must first upgrade
    to 2.025.37 (which ships migration kpi.0069) before upgrading to this
    version. Without that migration, the reversion FK is still present in the
    database and the cleanup migrations in this release cannot run correctly.

    Instances with Stripe enabled that upgrade from a release older than
    2.026.12 must first upgrade to 2.026.12 (which ships dj-stripe 2.9). dj-stripe
    2.10 squashed its migrations into a new `0001_initial`, which has the same
    name as the old one and thus counts as applied, so it would drop its columns
    from a schema that misses the 2.9 changes.

    Each entry lists the migrations of which at least one must be applied: the
    prerequisite, and the later ones that a fresh installation runs instead.
    Apps that are not installed, or that have no migration applied yet, are
    skipped.
    """

    REQUIRED_MIGRATIONS = [
        (
            'kpi',
            ['0069_alter_assetversion_reversion_version'],
            'KPI.E024',
            (
                'Migration kpi.0069 has not been applied. '
                'You must upgrade to release 2.025.37 before upgrading to '
                'this version. See the release notes for the required upgrade '
                'path.'
            ),
        ),
        (
            'djstripe',
            ['0014_2_9a', '0002_2_10'],
            'KPI.E025',
            (
                'Migration djstripe.0014_2_9a has not been applied. '
                'You must upgrade to release 2.026.12 before upgrading to '
                'this version. See the release notes for the required upgrade '
                'path.'
            ),
        ),
    ]

    def do_checks(self, app_configs, **kwargs):
        errors = []
        connection = connections['default']

        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT 1 FROM pg_tables"
                    " WHERE tablename = 'django_migrations' LIMIT 1"
                )
                if not cursor.fetchone():
                    # Fresh installation — django_migrations does not exist yet.
                    return errors

                cursor.execute(
                    "SELECT 1 FROM django_migrations WHERE app = 'kpi' LIMIT 1"
                )
                if not cursor.fetchone():
                    # No kpi migrations applied at all — fresh installation.
                    return errors

                for app, names, error_id, hint in self.REQUIRED_MIGRATIONS:
                    if not apps.is_installed(app):
                        continue
                    cursor.execute(
                        'SELECT name FROM django_migrations WHERE app = %s', [app]
                    )
                    applied = {name for (name,) in cursor.fetchall()}
                    if applied and applied.isdisjoint(names):
                        errors.append(
                            Error(
                                f'Required migration {app}.{names[0]} has not been applied.',
                                hint=hint,
                                id=error_id,
                            )
                        )
        except (OperationalError, ProgrammingError):
            pass

        return errors

    def as_check(self):
        """
        For use with django.core.checks.register().
        """

        def wrapper(*args, **kwargs):
            return self.do_checks(*args, **kwargs)

        return wrapper
