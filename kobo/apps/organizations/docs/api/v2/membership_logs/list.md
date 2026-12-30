## List organization membership logs

Lists the membership events of an organization, most recent first.

* Only accessible by the organization's owner and admins.
* Events older than the log history included in the organization's plan are not returned.

### Actions

* `invite-member`: a user was invited. Resending an invite is not an event.
* `accept-member-invite`: a user accepted an invite and joined the organization.
* `update-member-role`: the role of a member changed. When a team ownership transfer is accepted, there is one event for each of the two members whose role changed.
* `remove-member`: a member was removed.

### Fields

* `user`, `username` and `user_uid` identify the user who performed the action. `user` is `null` if their account has been deleted.
* `metadata.modified_user_username` is the user who was invited, joined, changed role or was removed. It is left out of an `invite-member` event sent to an email address.
* `metadata.recipient_email` is the invited email address. It is left out if the invite was sent to a username.
* `metadata.previous_role` and `metadata.new_role` are left out where they do not apply.
