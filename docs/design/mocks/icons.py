"""The app's line icons as the mocks draw them: web/src/lineIcons.ts, one 2px stroke in the text's colour."""

ICON_PATHS = {
    "chat": "M5.5 4.5h13a1.5 1.5 0 0 1 1.5 1.5v8.5a1.5 1.5 0 0 1-1.5 1.5H11l-4.5 3.5V16h-1A1.5 1.5 0 0 1 4 14.5V6"
            "a1.5 1.5 0 0 1 1.5-1.5z",
    "pencil": "M4.5 19.5l1-4L15.5 5.5l3 3-10 10zM13.5 7.5l3 3",
}


def icon(name: str, size: int = 16, color: str = "currentColor") -> str:
    """One icon as inline SVG, `size` px square."""
    return (f'<svg viewBox="0 0 24 24" width="{size}" height="{size}" fill="none" stroke="{color}" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-3px;flex:none">'
            f'<path d="{ICON_PATHS[name]}"/></svg>')
