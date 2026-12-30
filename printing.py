# -*- coding: utf-8 -*-
"""
Printing through the standard Windows print dialog.
"""

import ctypes
from ctypes import wintypes

from PIL import Image, ImageWin

PD_NOSELECTION = 0x4
PD_NOPAGENUMS = 0x8
PD_RETURNDC = 0x100
PD_USEDEVMODECOPIESANDCOLLATE = 0x40000

# GetDeviceCaps indexes; the size is that of the printable area, not of the paper
HORZRES, VERTRES, LOGPIXELSX, LOGPIXELSY = 8, 10, 88, 90


class PRINTDLG(ctypes.Structure):
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 1
        _layout_ = 'ms'
    _fields_ = [
        ('lStructSize', wintypes.DWORD),
        ('hwndOwner', wintypes.HWND),
        ('hDevMode', wintypes.HGLOBAL),
        ('hDevNames', wintypes.HGLOBAL),
        ('hDC', wintypes.HDC),
        ('Flags', wintypes.DWORD),
        ('nFromPage', wintypes.WORD),
        ('nToPage', wintypes.WORD),
        ('nMinPage', wintypes.WORD),
        ('nMaxPage', wintypes.WORD),
        ('nCopies', wintypes.WORD),
        ('hInstance', wintypes.HINSTANCE),
        ('lCustData', wintypes.LPARAM),
        ('lpfnPrintHook', ctypes.c_void_p),
        ('lpfnSetupHook', ctypes.c_void_p),
        ('lpPrintTemplateName', wintypes.LPCWSTR),
        ('lpSetupTemplateName', wintypes.LPCWSTR),
        ('hPrintTemplate', wintypes.HGLOBAL),
        ('hSetupTemplate', wintypes.HGLOBAL),
    ]


class DOCINFO(ctypes.Structure):
    _fields_ = [
        ('cbSize', ctypes.c_int),
        ('lpszDocName', wintypes.LPCWSTR),
        ('lpszOutput', wintypes.LPCWSTR),
        ('lpszDatatype', wintypes.LPCWSTR),
        ('fwType', wintypes.DWORD),
    ]


gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.StartDocW.argtypes = [wintypes.HDC, ctypes.POINTER(DOCINFO)]
for _name in ('StartPage', 'EndPage', 'EndDoc', 'AbortDoc', 'DeleteDC'):
    getattr(gdi32, _name).argtypes = [wintypes.HDC]


def choose_printer(owner):
    """
    Show the print dialog. Return a device context to print on, or None if it was cancelled.
    Do not call this on the Tk thread: the dialog's event loop would run Tk callbacks inside it.
    """
    comdlg32 = ctypes.WinDLL('comdlg32')
    comdlg32.PrintDlgW.argtypes = [ctypes.POINTER(PRINTDLG)]
    kernel32 = ctypes.WinDLL('kernel32')
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]

    dialog = PRINTDLG(lStructSize=ctypes.sizeof(PRINTDLG), hwndOwner=owner, nCopies=1,
                      Flags=PD_RETURNDC | PD_NOSELECTION | PD_NOPAGENUMS | PD_USEDEVMODECOPIESANDCOLLATE)
    accepted = comdlg32.PrintDlgW(ctypes.byref(dialog))
    for handle in (dialog.hDevMode, dialog.hDevNames):
        if handle:
            kernel32.GlobalFree(handle)
    if accepted:
        return dialog.hDC
    error = comdlg32.CommDlgExtendedError()
    if error:
        raise OSError(f'The print dialog could not be opened (error 0x{error:x}). Is a printer installed?')
    return None


def print_images(dc, images, title, output=None):
    """
    Print each image on its own page, as large as the printer's minimum margins allow.
    An image is turned sideways if it fits the page better that way.
    """
    def check(result):
        if result <= 0:
            raise ctypes.WinError(ctypes.get_last_error())

    page_width, page_height = gdi32.GetDeviceCaps(dc, HORZRES), gdi32.GetDeviceCaps(dc, VERTRES)
    dpi_x, dpi_y = gdi32.GetDeviceCaps(dc, LOGPIXELSX), gdi32.GetDeviceCaps(dc, LOGPIXELSY)
    info = DOCINFO(cbSize=ctypes.sizeof(DOCINFO), lpszDocName=title, lpszOutput=output)
    check(gdi32.StartDocW(dc, ctypes.byref(info)))
    try:
        for image in images:
            if (image.width > image.height) != (page_width / dpi_x > page_height / dpi_y):
                image = image.transpose(Image.Transpose.ROTATE_90)
            # inches per image pixel
            scale = min(page_width / dpi_x / image.width, page_height / dpi_y / image.height)
            width, height = round(image.width * scale * dpi_x), round(image.height * scale * dpi_y)
            left, top = (page_width - width) // 2, (page_height - height) // 2
            check(gdi32.StartPage(dc))
            ImageWin.Dib(image).draw(ImageWin.HDC(dc), (left, top, left + width, top + height))
            check(gdi32.EndPage(dc))
    except BaseException:
        gdi32.AbortDoc(dc)
        raise
    check(gdi32.EndDoc(dc))


def print_with_dialog(owner, images, title):
    """Ask for a printer and print. Return False if the user cancelled."""
    dc = choose_printer(owner)
    if not dc:
        return False
    try:
        print_images(dc, images, title)
    finally:
        gdi32.DeleteDC(dc)
    return True
