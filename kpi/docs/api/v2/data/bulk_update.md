## Bulk updating of submissions

Where `<field_to_update_n>` is a string and should be an existing XML field value of the submissions.
If `<field_to_update_n>` is part of a group or nested group, the field must follow the group hierarchy
structure, i.e.:

If the field is within a group called `group_1`, the field name is `question_1` and the new value is `new value`,
the payload should contain an item with the following structure:

*"group_1/question_1": "new value"*


Similarly, if there are `N` nested groups, the structure will be:

*"group_1/sub_group_1/.../sub_group_n/question_1": "new value"*


To update questions inside a repeat group, pass a list. The n-th item updates the n-th repetition,
and its keys are full paths:

*"group_1/repeat_1": [{"group_1/repeat_1/question_1": "new value"}, {"group_1/repeat_1/question_2": "other value"}]*

Only the listed fields change. Other fields, and repetitions after the last item, are left as they are.
Items beyond the existing repetitions are added. Repetitions cannot be removed this way.

A single repetition can also be targeted by its position, starting at 1:

*"group_1/repeat_1[2]/question_1": "new value"*
