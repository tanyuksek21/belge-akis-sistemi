def humanize_duration(delta):
    """Süreyi en çok iki birimle okunur yazar: "2 gün 3 saat", "5 saat 10 dakika"."""
    total = int(delta.total_seconds())
    if total < 60:
        return "1 dakikadan az"
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    parts = []
    for value, name in ((days, "gün"), (hours, "saat"), (minutes, "dakika")):
        if value:
            parts.append(f"{value} {name}")
    return " ".join(parts[:2])
