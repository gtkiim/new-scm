from decimal import Decimal

from django import template
from django.contrib.humanize.templatetags.humanize import intcomma
from django.utils.html import format_html

register = template.Library()


def _cls(v):
    return "up" if v > 0 else "down" if v < 0 else "flat"


@register.filter
def pct(v):
    """증감률·인상률: ▲ +12.3% (빨강) / ▼ -4.0% (파랑) / 0.0%."""
    if v is None:
        return ""
    v = float(v)
    mark = "▲ " if v > 0 else "▼ " if v < 0 else ""
    return format_html('<span class="{}">{}{}%</span>', _cls(v), mark, f"{v:+.1f}" if v else "0.0")


@register.filter
def money_delta(v, digits=0):
    """증감액: +1,234 / -567."""
    if v is None:
        return ""
    v = Decimal(v)
    digits = 0 if v == v.to_integral_value() else int(digits)
    text = intcomma(f"{abs(v):.{digits}f}")
    return format_html('<span class="{}">{}{}</span>', _cls(v), "+" if v > 0 else "-" if v < 0 else "", text)


@register.filter
def price(v):
    """단가: 소수점 아래가 0이면 떼고, 있으면 2자리까지."""
    v = Decimal(v)
    return intcomma(f"{v:.0f}") if v == v.to_integral_value() else intcomma(f"{v:.2f}".rstrip("0"))
