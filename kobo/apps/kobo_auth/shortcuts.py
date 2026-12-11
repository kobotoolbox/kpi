from typing import TYPE_CHECKING

from django.contrib.auth import get_user_model

if TYPE_CHECKING:
    # Type checkers cannot follow `get_user_model()`: they read the class from
    # its module, so that `User` is valid in type annotations
    from .models import User  # noqa: F401
else:
    User = get_user_model()
