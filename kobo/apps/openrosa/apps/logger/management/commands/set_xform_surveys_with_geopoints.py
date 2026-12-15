#!/usr/bin/env python
from django.core.management.base import BaseCommand

from kobo.apps.openrosa.apps.logger.models.xform import XForm
from kobo.apps.openrosa.libs.utils.model_tools import queryset_iterator


class Command(BaseCommand):
    help = "Import a folder of XForms for ODK."
    def handle(self, *args, **kwargs):
        xforms = XForm.objects.all()
        total = xforms.count()
        count = 0
        for xform in queryset_iterator(XForm.objects.all()):
            has_geo = xform.geocoded_submission_count() > 0
            try:
                xform.instances_with_geopoints = has_geo
                xform.save()
            except Exception as e:
                print(e)
            else:
                count += 1
        print("%d of %d forms processed." % (count, total))
