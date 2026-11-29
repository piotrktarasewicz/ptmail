"""Oznacza zakresy pola RichEdit jako linki, co wxPython nie ma w swoim API."""

import ctypes
from ctypes import wintypes

EM_SETSEL = 0x00B1
EM_SETCHARFORMAT = 0x0444
SCF_SELECTION = 0x0001
CFM_LINK = 0x00000020
CFE_LINK = 0x00000020
WM_SETREDRAW = 0x000B
EM_SETOPTIONS = 0x044D
EM_GETOPTIONS = 0x044E
ECOOP_SET = 1
ECOOP_AND = 3
AUTO_SCROLL = 0x40 | 0x80  # ECO_AUTOVSCROLL | ECO_AUTOHSCROLL

_user32 = ctypes.WinDLL("user32")
_user32.SendMessageW.argtypes = (
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)
_user32.SendMessageW.restype = wintypes.LPARAM


class CHARFORMAT2W(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwMask", wintypes.DWORD),
        ("dwEffects", wintypes.DWORD),
        ("yHeight", wintypes.LONG),
        ("yOffset", wintypes.LONG),
        ("crTextColor", wintypes.DWORD),
        ("bCharSet", wintypes.BYTE),
        ("bPitchAndFamily", wintypes.BYTE),
        ("szFaceName", wintypes.WCHAR * 32),
        ("wWeight", wintypes.WORD),
        ("sSpacing", wintypes.SHORT),
        ("crBackColor", wintypes.DWORD),
        ("lcid", wintypes.DWORD),
        ("dwReserved", wintypes.DWORD),
        ("sStyle", wintypes.SHORT),
        ("wKerning", wintypes.WORD),
        ("bUnderlineType", wintypes.BYTE),
        ("bAnimation", wintypes.BYTE),
        ("bRevAuthor", wintypes.BYTE),
        ("bUnderlineColor", wintypes.BYTE),
    ]


def mark_links(text_ctrl, ranges):
    hwnd = text_ctrl.GetHandle()
    style = CHARFORMAT2W()
    style.cbSize = ctypes.sizeof(CHARFORMAT2W)
    style.dwMask = CFM_LINK
    style.dwEffects = CFE_LINK
    # Bez samoczynnego przewijania do zaznaczenia oznaczanie setek linków w widocznym
    # polu, np. po Alt+strzałce, trwa ponad dwa razy krócej.
    options = _user32.SendMessageW(hwnd, EM_GETOPTIONS, 0, 0)
    _user32.SendMessageW(hwnd, EM_SETOPTIONS, ECOOP_AND, options & ~AUTO_SCROLL)
    _user32.SendMessageW(hwnd, WM_SETREDRAW, 0, 0)
    try:
        for start, end, _link in ranges:
            _user32.SendMessageW(hwnd, EM_SETSEL, start, end)
            _user32.SendMessageW(
                hwnd, EM_SETCHARFORMAT, SCF_SELECTION, ctypes.addressof(style)
            )
        _user32.SendMessageW(hwnd, EM_SETSEL, 0, 0)
    finally:
        _user32.SendMessageW(hwnd, WM_SETREDRAW, 1, 0)
        _user32.SendMessageW(hwnd, EM_SETOPTIONS, ECOOP_SET, options)
        text_ctrl.Refresh()
