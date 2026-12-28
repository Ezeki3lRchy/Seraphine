"""
Windows UI Automation, the interface screen readers use, as far as Seraphine needs it: find a
control in another program's window by its id, set its text, tick it, press it. No keystroke is
simulated and nothing goes through the clipboard, so a text can only reach the control it was
meant for. Plain ctypes; the interfaces are those of UIAutomationClient.h.

    with Automation() as automation:          # on a worker thread
        box = automation.window(hwnd).find("username")
        box.setText("...")

Every call into the other program may fail or take a few seconds: AutomationError.
"""
import ctypes
import uuid
import weakref
from ctypes import POINTER, byref, c_int, c_long, c_uint, c_ushort, c_void_p

CONNECT_MS = 2000  # a program that hangs would otherwise hold the call for as long
CALL_MS = 5000

_CLSCTX_INPROC_SERVER = 0x1
_CHANGED_MODE = 0x80010106  # the thread was initialized for COM in another way, which works too
_DESCENDANTS = 4
_BUTTON = 50000
_CONTROL_TYPE, _AUTOMATION_ID = 30003, 30011
_INVOKE, _VALUE, _TOGGLE = 10000, 10002, 10015
_VT_I4, _VT_BSTR = 3, 8

_CUIAUTOMATION8 = "e22ad333-b25f-460c-83d0-0581107395c9"
_IUIAUTOMATION2 = "34723aff-0c9d-49d0-9896-7ab52df8cd8a"
_PATTERN_INTERFACES = {
    _INVOKE: "fb377fbe-8ea6-46d5-9c73-6499642d3059",
    _VALUE: "a94cd8b1-0844-4cd6-9d2d-640537ab39e9",
    _TOGGLE: "94cf8058-9b8d-4ab9-8bfd-4cd0a33c8c70",
}

# position of each method in its interface (0-2 are those of IUnknown)
_RELEASE = 2
_COMPARE_ELEMENTS, _ELEMENT_FROM_HANDLE, _CREATE_PROPERTY_CONDITION = 3, 6, 23
_PUT_CONNECTION_TIMEOUT, _PUT_TRANSACTION_TIMEOUT = 61, 63
_FIND_FIRST, _FIND_ALL, _GET_CURRENT_PATTERN_AS = 5, 6, 14
_CURRENT_IS_ENABLED, _CURRENT_CLASS_NAME, _CURRENT_IS_PASSWORD = 28, 30, 35
_ARRAY_LENGTH, _ARRAY_GET_ELEMENT = 3, 4
_INVOKE_INVOKE = 3
_VALUE_SET_VALUE, _VALUE_CURRENT_VALUE = 3, 4
_TOGGLE_TOGGLE, _TOGGLE_CURRENT_STATE = 3, 4


class AutomationError(Exception):
    """The message names the failed call and Windows' error number, never a text."""


class _VariantValue(ctypes.Union):
    _fields_ = [("number", c_int), ("text", c_void_p), ("size", c_void_p * 2)]


class _Variant(ctypes.Structure):
    _fields_ = [("kind", c_ushort), ("reserved", c_ushort * 3), ("value", _VariantValue)]


def _guid(text):
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _checked(result, what):
    if result < 0:
        raise AutomationError(f"{what}: 0x{result & 0xFFFFFFFF:08X}")


class _Text:
    """A BSTR. Its characters are overwritten before the memory is given back."""

    def __init__(self, text=None):
        self._library = library = ctypes.WinDLL("oleaut32")
        library.SysAllocStringLen.restype = c_void_p
        library.SysAllocStringLen.argtypes = (ctypes.c_wchar_p, c_uint)
        library.SysStringLen.restype = c_uint
        library.SysStringLen.argtypes = library.SysFreeString.argtypes = (c_void_p,)
        library.SysFreeString.restype = None
        self.pointer = c_void_p()
        if text is not None:
            self.pointer.value = library.SysAllocStringLen(text, len(text.encode("utf-16-le")) // 2)

    def __len__(self):
        return self._library.SysStringLen(self.pointer)

    def __str__(self):
        return ctypes.wstring_at(self.pointer, len(self)) if self.pointer else ""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.pointer:
            ctypes.memset(self.pointer, 0, len(self) * 2)
            self._library.SysFreeString(self.pointer)
            self.pointer = c_void_p()


class _Object:
    """A COM object, given back when nothing uses it any more and at the latest when the
    Automation it came from closes."""

    def __init__(self, automation, pointer):
        self._automation = automation
        self._pointer = pointer
        automation._objects.add(self)

    def _call(self, position, what, types=(), values=()):
        if not self._pointer:
            raise AutomationError(f"{what}: closed")
        methods = ctypes.cast(self._pointer, POINTER(POINTER(c_void_p)))[0]
        method = ctypes.WINFUNCTYPE(c_long, c_void_p, *types)(methods[position])
        _checked(method(self._pointer, *values), what)

    def _get(self, position, what, kind, types=(), values=()):
        """The value of the method's last parameter, its result"""
        result = kind()
        self._call(position, what, (*types, POINTER(kind)), (*values, byref(result)))
        return result

    def release(self):
        if self._pointer:
            pointer, self._pointer = self._pointer, None
            methods = ctypes.cast(pointer, POINTER(POINTER(c_void_p)))[0]
            ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(methods[_RELEASE])(pointer)

    __del__ = release


class Element(_Object):

    def _made(self, kind, pointer):
        return kind(self._automation, pointer) if pointer else None

    def find(self, automationId):
        """The first control below this one with the id, or None"""
        with _Text(automationId) as text:
            condition = self._automation._condition(
                _AUTOMATION_ID, _Variant(_VT_BSTR, value=_VariantValue(text=text.pointer.value)))
        return self._made(Element, self._get(
            _FIND_FIRST, "FindFirst", c_void_p, (c_int, c_void_p),
            (_DESCENDANTS, condition._pointer)))

    def buttons(self):
        condition = self._automation._condition(
            _CONTROL_TYPE, _Variant(_VT_I4, value=_VariantValue(number=_BUTTON)))
        found = self._made(_Object, self._get(
            _FIND_ALL, "FindAll", c_void_p, (c_int, c_void_p), (_DESCENDANTS, condition._pointer)))
        if found is None:
            return []
        return [self._made(Element, found._get(_ARRAY_GET_ELEMENT, "GetElement", c_void_p,
                                               (c_int,), (i,)))
                for i in range(found._get(_ARRAY_LENGTH, "Length", c_int).value)]

    def isSame(self, other):
        return self._automation._isSame(self, other)

    def isEnabled(self):
        return bool(self._get(_CURRENT_IS_ENABLED, "IsEnabled", c_int).value)

    def isPassword(self):
        """Shows what is typed as dots"""
        return bool(self._get(_CURRENT_IS_PASSWORD, "IsPassword", c_int).value)

    def classes(self):
        """The names in the class list of a web page's control"""
        with _Text() as text:
            self._call(_CURRENT_CLASS_NAME, "ClassName", (POINTER(c_void_p),),
                       (byref(text.pointer),))
            return str(text).split()

    def _pattern(self, number):
        pattern = self._made(_Object, self._get(
            _GET_CURRENT_PATTERN_AS, "GetCurrentPatternAs", c_void_p, (c_int, c_void_p),
            (number, ctypes.cast(_guid(_PATTERN_INTERFACES[number]), c_void_p))))
        if pattern is None:
            raise AutomationError(f"pattern {number}: not supported")
        return pattern

    def setText(self, value):
        with _Text(value) as text:
            self._pattern(_VALUE)._call(_VALUE_SET_VALUE, "SetValue", (c_void_p,), (text.pointer,))

    def _currentText(self, text):
        self._pattern(_VALUE)._call(_VALUE_CURRENT_VALUE, "Value", (POINTER(c_void_p),),
                                    (byref(text.pointer),))

    def text(self):
        with _Text() as text:
            self._currentText(text)
            return str(text)

    def textLength(self):
        """In UTF-16 units, without making a copy of the text"""
        with _Text() as text:
            self._currentText(text)
            return len(text)

    def isOn(self):
        return self._pattern(_TOGGLE)._get(_TOGGLE_CURRENT_STATE, "ToggleState", c_int).value == 1

    def toggle(self):
        self._pattern(_TOGGLE)._call(_TOGGLE_TOGGLE, "Toggle")

    def press(self):
        self._pattern(_INVOKE)._call(_INVOKE_INVOKE, "Invoke")


class Automation:
    """Use it on one worker thread only."""

    def __init__(self):
        self._objects = weakref.WeakSet()
        self._root = None
        self._uninitialize = None

    def __enter__(self):
        ole = ctypes.WinDLL("ole32")
        result = ole.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED
        if result & 0xFFFFFFFF != _CHANGED_MODE:
            _checked(result, "CoInitializeEx")
            self._uninitialize = ole.CoUninitialize
        try:
            pointer = c_void_p()
            ole.CoCreateInstance.argtypes = (c_void_p, c_void_p, ctypes.c_ulong, c_void_p,
                                             POINTER(c_void_p))
            _checked(ole.CoCreateInstance(_guid(_CUIAUTOMATION8), None, _CLSCTX_INPROC_SERVER,
                                          _guid(_IUIAUTOMATION2), byref(pointer)),
                     "CoCreateInstance")
            self._root = _Object(self, pointer)
            for position, value in ((_PUT_CONNECTION_TIMEOUT, CONNECT_MS),
                                    (_PUT_TRANSACTION_TIMEOUT, CALL_MS)):
                self._root._call(position, "Timeout", (c_uint,), (value,))
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        for item in list(self._objects):
            item.release()
        if self._uninitialize is not None:
            uninitialize, self._uninitialize = self._uninitialize, None
            uninitialize()

    def _condition(self, number, value):
        pointer = self._root._get(_CREATE_PROPERTY_CONDITION, "CreatePropertyCondition", c_void_p,
                                  (c_int, _Variant), (number, value))
        return _Object(self, pointer)

    def _isSame(self, one, other):
        return bool(self._root._get(_COMPARE_ELEMENTS, "CompareElements", c_int,
                                    (c_void_p, c_void_p), (one._pointer, other._pointer)).value)

    def window(self, hwnd):
        pointer = self._root._get(_ELEMENT_FROM_HANDLE, "ElementFromHandle", c_void_p,
                                  (c_void_p,), (hwnd,))
        if not pointer:
            raise AutomationError("ElementFromHandle: nothing")
        return Element(self, pointer)
