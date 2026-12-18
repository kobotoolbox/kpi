from django.urls import re_path

from kpi.utils.permissions import user_passes_test_or_403
from .views import (
    MarkdownxUploaderFileContentView,
    MarkdownxUploaderImageUploadView,
)

urlpatterns = [
    re_path(
        r'^image-upload/',
        user_passes_test_or_403(lambda user: user.is_superuser)(
            MarkdownxUploaderImageUploadView.as_view()
        ),
        name='markdownx-uploader-image-upload'
    ),
    re_path(
        r'^file/(?P<path>.*)$',
        MarkdownxUploaderFileContentView.as_view(),
        name='markdownx-uploader-file-content'
    ),
]
