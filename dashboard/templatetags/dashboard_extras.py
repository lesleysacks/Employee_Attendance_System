from django import template

register = template.Library()


@register.filter
def format_duration(value):
    try:
        minutes = max(0, int(value or 0))
    except (TypeError, ValueError):
        return "0m"
    hours, remaining_minutes = divmod(minutes, 60)
    if hours and remaining_minutes:
        return f"{hours}h {remaining_minutes}m"
    if hours:
        return f"{hours}h"
    return f"{remaining_minutes}m"
