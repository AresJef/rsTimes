//! Shared static character views for CPython Unicode and native UTF8 columns.
use pyo3::{ffi, prelude::*, types::PyString};
use std::{ffi::c_void, marker::PhantomData};

/// Copy Python code points into an independently owned Unicode result.
/// This is the existing configuration decoder, shared with format adapters.
pub(crate) fn unicode<'py>(py: Python<'py>, points: &[u32]) -> PyResult<Bound<'py, PyString>> {
    if points.iter().any(|&point| point > 0x10ffff) {
        return Err(crate::error_context::value_error(
            "invalid Unicode code point",
        ));
    }
    // SAFETY: every point is in Python's Unicode range (surrogates included).
    // The live slice remains valid while the public C API copies its contents.
    unsafe {
        Bound::from_owned_ptr_or_err(
            py,
            ffi::PyUnicode_FromKindAndData(
                ffi::PyUnicode_4BYTE_KIND as i32,
                points.as_ptr().cast(),
                points.len() as isize,
            ),
        )
    }?
    .cast_into::<PyString>()
    .map_err(Into::into)
}

pub(crate) use rstimes_core::parser::text_utf8::{
    CharacterRead, ascii_letter, digit, space, tokenize,
};

use rstimes_core::parser::text_utf8::UnicodeVersion;

/// The target CPython minor version determines both native text classifiers.
pub(crate) const UNICODE: UnicodeVersion = if cfg!(Py_3_15) {
    UnicodeVersion::V17_0
} else if cfg!(Py_3_14) {
    UnicodeVersion::V16_0
} else if cfg!(Py_3_13) {
    UnicodeVersion::V15_1
} else {
    UnicodeVersion::V15_0
};

pub(crate) struct TextView<'a> {
    data: *const c_void,
    kind: u32,
    length: usize,
    owner: PhantomData<&'a Bound<'a, PyString>>,
}

impl<'a> TextView<'a> {
    pub(crate) fn new(input: &'a Bound<'_, PyString>) -> Self {
        // SAFETY: PyString is ready immutable Unicode; the borrowed Bound keeps
        // its storage alive even while configuration callbacks execute.
        unsafe {
            Self {
                data: ffi::PyUnicode_DATA(input.as_ptr()),
                kind: ffi::PyUnicode_KIND(input.as_ptr()),
                length: ffi::PyUnicode_GET_LENGTH(input.as_ptr()) as usize,
                owner: PhantomData,
            }
        }
    }
    #[inline]
    pub(crate) fn len(&self) -> usize {
        self.length
    }
    /// Borrow ASCII storage without an encoding conversion.
    #[inline]
    pub(crate) fn as_ascii_str(&self) -> Option<&'a str> {
        if self.kind != ffi::PyUnicode_1BYTE_KIND {
            return None;
        }
        // SAFETY: the immutable owner retains the complete one-byte span.
        let bytes = unsafe { std::slice::from_raw_parts(self.data.cast::<u8>(), self.length) };
        if !bytes.is_ascii() {
            return None;
        }
        // SAFETY: ASCII is valid UTF-8.
        Some(unsafe { std::str::from_utf8_unchecked(bytes) })
    }

    /// Limit the view while retaining its borrowed Python owner.
    pub(super) fn truncate(&mut self, end: usize) {
        self.length = end.min(self.length);
    }
    #[inline]
    pub(super) fn get(&self, index: usize) -> u32 {
        if index >= self.length {
            return 0;
        }
        // SAFETY: index is checked; CPython's kind selects the actual storage.
        unsafe {
            match self.kind {
                1 => *self.data.cast::<u8>().add(index) as u32,
                2 => *self.data.cast::<u16>().add(index) as u32,
                4 => *self.data.cast::<u32>().add(index),
                _ => 0,
            }
        }
    }
    pub(super) fn range(&self, start: usize, end: usize) -> Vec<u32> {
        CharacterRead::range(self, start, end)
    }
}

impl CharacterRead for TextView<'_> {
    #[inline]
    fn unicode(&self) -> UnicodeVersion {
        UNICODE
    }
    #[inline]
    fn len(&self) -> usize {
        self.len()
    }
    #[inline]
    fn get(&self, index: usize) -> u32 {
        self.get(index)
    }
    fn truncate(&mut self, end: usize) {
        self.truncate(end);
    }
    #[inline(always)]
    fn byte_slice(&self) -> Option<&[u8]> {
        if self.kind != 1 {
            return None;
        }
        // SAFETY: the original Python view owns the immutable one-byte Unicode
        // span for this lifetime, including any logical truncation.
        Some(unsafe { std::slice::from_raw_parts(self.data.cast::<u8>(), self.length) })
    }
}
