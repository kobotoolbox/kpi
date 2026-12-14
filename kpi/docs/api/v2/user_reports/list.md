# List user reports

⚠️ _Only available to superusers_

## Filterable fields by string:

Supports partial filtering
- username
- first_name
- last_name
- email
- user_uid
- organization__name
- organization__role (e.g., admin, member, owner)
- organization__website
- extra_details__data__organization_type
- `extra_details__data__<field>` (other string fields, e.g., name, sector, country...)

## Filterable fields by int:

Supports exact matching and range operators (e.g., gte, lte)

**Total NLP Usage**
- service_usage__total_nlp_usage__asr_seconds_all_time
- service_usage__total_nlp_usage__mt_characters_all_time
- service_usage__total_nlp_usage__llm_requests_all_time
- service_usage__total_nlp_usage__asr_seconds_current_period
- service_usage__total_nlp_usage__mt_characters_current_period
- service_usage__total_nlp_usage__llm_requests_current_period

**Total Storage/Submissions**
- service_usage__total_storage_bytes
- service_usage__total_submission_count__cumulative
- service_usage__total_submission_count__current_period

**Service Usage Balances**

Prefix: `service_usage__balances__<metric>__<value>`

Metric:
- submission
- asr_seconds
- mt_characters
- storage_bytes
- llm_requests

Value:
- balance_value
- balance_percent
- effective_limit

Ex: `service_usage__balances__submission__balance_value`

**Asset Count**
- asset_count
- active_project_count

## Filterable fields by date:
Supports exact matching and range operators (e.g., gte, lte)

- date_joined
- last_login
- last_updated (Represents the last modified timestamp of the materialized view)
- extra_details__date_removal_requested
- extra_details__date_removed
- extra_details_password_date_changed

## Filterable fields by boolean:

- is_superuser
- is_staff
- is_active
- validated_email
- extra_details__validated_password
- mfa_is_active
- sso_is_active
- accepted_tos
- extra_details__data__newsletter_subscription
- service_usage__balances__*metric*__exceeded (metric: submission, asr_seconds, mt_characters, storage_bytes, llm_requests)
- account_restricted

## Filterable fields by list:

Subscription filtering:

Has subscriptions

`?q=subscriptions__0__id__isnull:False`

No subscriptions

`?q=subscriptions__0__id__isnull:True`

Subscription id

`?q=subscriptions[]__id:sub_1QwPItAR39rDI89stzLJ040p`

Active subscriptions

`?q=subscriptions[]__status:active`

## Ordering

`?ordering=<field>`, or `?ordering=-<field>` for descending order. Default: `username`.

- username
- email
- date_joined
- last_login
- service_usage__total_storage_bytes
- service_usage__total_submission_count__current_period
- service_usage__total_submission_count__cumulative
- service_usage__total_nlp_usage__asr_seconds_all_time
- service_usage__total_nlp_usage__mt_characters_all_time
- asset_count
- active_project_count

## Pagination

**Cursor (default)**

Use the cursor to export every row: each page costs the same, however deep it is, and a refresh of the data in the middle of an export does not duplicate or skip rows.

1. Request the first page: `?limit=<page size>`
2. Follow the `next` URL of each response until it is `null`.

Rows come in `username` order. `cursor` cannot be used with `ordering`, `start`, `offset`, `page` or `page_size`: the response is then `400 Bad Request`. An invalid `cursor` returns `404 Not Found`. Filters (`q`) still apply.

**Offset**

`?start=<index>&limit=<page size>`

Any of `ordering`, `start`, `offset`, `page` or `page_size` switches to offset pagination. A deep `start` gets slower, since every row before it is read again.
