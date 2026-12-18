"""Niron display translations. Keep submitted values and model data unchanged."""
import json
from pathlib import Path

from django import template
from django.forms.boundfield import BoundField
from django.forms.renderers import DjangoTemplates
from django.utils.translation import get_language

register = template.Library()
KHMER = json.loads(Path(__file__).with_name("khmer.json").read_text(encoding="utf-8"))


@register.filter
def ui(value):
    if get_language() != "km" or value is None:
        return value
    key = " ".join(str(value).split()).casefold()
    return KHMER.get(key, value)


@register.simple_tag(name="ui")
def translate_label(text):
    return ui(str(text))


class LocalBoundField(BoundField):
    def __init__(self, form, field, name):
        super().__init__(form, field, name)
        self.label = ui(self.label)
        self.help_text = ui(self.help_text)


class FormRenderer(DjangoTemplates):
    bound_field_class = LocalBoundField

    def render(self, template_name, context, request=None):
        if get_language() == "km":
            widget = context.get("widget")
            if widget:
                attrs = widget.get("attrs", {})
                if "placeholder" in attrs:
                    attrs["placeholder"] = ui(attrs["placeholder"])
                for _, options, _ in widget.get("optgroups", ()):
                    for option in options:
                        # ModelChoice labels are business data.
                        if not hasattr(option["value"], "instance"):
                            option["label"] = ui(option["label"])
            if template_name.startswith("django/forms/errors/") and "errors" in context:
                context = dict(context, errors=[ui(e) for e in context["errors"]])
        return super().render(template_name, context, request)


@register.simple_tag
def ui_js(text):
    """Escape a translated literal embedded in a JavaScript string."""
    from django.utils.html import escapejs
    return escapejs(ui(str(text)))


@register.filter
def request_choices(catalog):
    if get_language() != "km":
        return catalog
    localized = dict(catalog)
    for group in ("kinds", "reasons", "conditions"):
        localized[group] = [(key, ui(label)) for key, label in catalog[group]]
    return localized


@register.filter
def permission_label(permission):
    if get_language() != "km":
        return permission.name
    action, _, model = permission.codename.partition("_")
    verbs = {"add": "បន្ថែម", "change": "កែប្រែ", "delete": "លុប", "view": "មើល"}
    if action not in verbs:
        return permission.name
    model_name = str(permission.content_type.name)
    return verbs[action] + " " + ui(model_name)


@register.simple_tag
def khmer_font(weight, print_mode=False):
    """Playwright set_content has no base URL for relative static files."""
    from django.templatetags.static import static
    from django.conf import settings
    from base64 import b64encode
    path = "niron/fonts/NotoSansKhmer-" + weight + ".ttf"
    if print_mode and get_language() == "km":
        font = Path(settings.BASE_DIR) / "static" / path
        return "data:font/ttf;base64," + b64encode(font.read_bytes()).decode("ascii")
    return static(path)
