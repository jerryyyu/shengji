"""The app's line icons as the mocks draw them: web/src/lineIcons.ts, one 2px stroke in the text's colour."""

ICON_PATHS = {
    "chat": "M5.5 4.5h13a1.5 1.5 0 0 1 1.5 1.5v8.5a1.5 1.5 0 0 1-1.5 1.5H11l-4.5 3.5V16h-1A1.5 1.5 0 0 1 4 14.5V6"
            "a1.5 1.5 0 0 1 1.5-1.5z",
    "die": "M6.5 4h11A2.5 2.5 0 0 1 20 6.5v11a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 17.5v-11A2.5 2.5 0 0 1 6.5 4z"
           "M9 9h.01M12 12h.01M15 15h.01",
    "flame": "M12 3.5c.6 3 4.5 4.8 4.5 9.5a4.5 4.5 0 0 1-9 0c0-2.2 1.2-3.7 2.2-4.6.2 1.5.9 2.4 1.8 2.9.6-2.8-.4-5.2.5-7.8z",
    "pencil": "M4.5 19.5l1-4L15.5 5.5l3 3-10 10zM13.5 7.5l3 3",
}


def icon(name: str, size: int = 16, color: str = "currentColor") -> str:
    """One icon as inline SVG, `size` px square."""
    return (f'<svg viewBox="0 0 24 24" width="{size}" height="{size}" fill="none" stroke="{color}" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-3px;flex:none">'
            f'<path d="{ICON_PATHS[name]}"/></svg>')
