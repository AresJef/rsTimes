//! Serialize owned SDK kwargs directly into Python containers.
#![forbid(unsafe_code)]

use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList, PyString, PyTuple};
use serde::ser::{self, Serialize, Serializer};

type Object<'py> = Bound<'py, PyAny>;
type Result<T> = std::result::Result<T, Error>;

#[derive(Debug)]
struct Error(PyErr);

impl From<PyErr> for Error {
    fn from(error: PyErr) -> Self {
        Self(error)
    }
}

impl From<std::convert::Infallible> for Error {
    fn from(error: std::convert::Infallible) -> Self {
        match error {}
    }
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        self.0.fmt(f)
    }
}

impl std::error::Error for Error {}

impl ser::Error for Error {
    fn custom<T: std::fmt::Display>(message: T) -> Self {
        Self(crate::error_context::runtime(message.to_string()))
    }
}

pub(crate) fn to_object<'py>(py: Python<'py>, value: &impl Serialize) -> PyResult<Object<'py>> {
    value
        .serialize(PythonSerializer(py))
        .map_err(|error| error.0)
}

pub(crate) fn to_dict<'py>(
    py: Python<'py>,
    value: &impl Serialize,
) -> PyResult<Bound<'py, PyDict>> {
    Ok(to_object(py, value)?.cast_into()?)
}

#[derive(Clone, Copy)]
struct PythonSerializer<'py>(Python<'py>);

macro_rules! numbers {
    ($($method:ident: $ty:ty),+ $(,)?) => {$(
        fn $method(self, value: $ty) -> Result<Self::Ok> {
            Ok(value.into_pyobject(self.0)?.into_any())
        }
    )+};
}

impl<'py> Serializer for PythonSerializer<'py> {
    type Ok = Object<'py>;
    type Error = Error;
    type SerializeSeq = List<'py>;
    type SerializeTuple = Tuple<'py>;
    type SerializeTupleStruct = Tuple<'py>;
    type SerializeTupleVariant = Tuple<'py>;
    type SerializeMap = Dict<'py>;
    type SerializeStruct = Dict<'py>;
    type SerializeStructVariant = Dict<'py>;

    numbers!(
        serialize_i8: i8, serialize_i16: i16, serialize_i32: i32, serialize_i64: i64,
        serialize_i128: i128, serialize_u8: u8, serialize_u16: u16, serialize_u32: u32,
        serialize_u64: u64, serialize_u128: u128, serialize_f32: f32, serialize_f64: f64,
    );

    fn serialize_bool(self, value: bool) -> Result<Self::Ok> {
        Ok(value.into_pyobject(self.0)?.to_owned().into_any())
    }

    fn serialize_char(self, value: char) -> Result<Self::Ok> {
        self.serialize_str(value.encode_utf8(&mut [0; 4]))
    }

    fn serialize_str(self, value: &str) -> Result<Self::Ok> {
        Ok(PyString::new(self.0, value).into_any())
    }

    fn serialize_bytes(self, value: &[u8]) -> Result<Self::Ok> {
        Ok(PyBytes::new(self.0, value).into_any())
    }

    fn serialize_none(self) -> Result<Self::Ok> {
        Ok(self.0.None().into_bound(self.0))
    }

    fn serialize_some<T: Serialize + ?Sized>(self, value: &T) -> Result<Self::Ok> {
        value.serialize(self)
    }

    fn serialize_unit(self) -> Result<Self::Ok> {
        self.serialize_none()
    }

    fn serialize_unit_struct(self, _: &'static str) -> Result<Self::Ok> {
        self.serialize_none()
    }

    fn serialize_unit_variant(
        self,
        _: &'static str,
        _: u32,
        variant: &'static str,
    ) -> Result<Self::Ok> {
        self.serialize_str(variant)
    }

    fn serialize_newtype_struct<T: Serialize + ?Sized>(
        self,
        _: &'static str,
        value: &T,
    ) -> Result<Self::Ok> {
        value.serialize(self)
    }

    fn serialize_newtype_variant<T: Serialize + ?Sized>(
        self,
        _: &'static str,
        _: u32,
        variant: &'static str,
        value: &T,
    ) -> Result<Self::Ok> {
        tagged(self.0, Some(variant), value.serialize(self)?)
    }

    fn serialize_seq(self, _: Option<usize>) -> Result<Self::SerializeSeq> {
        Ok(List(PyList::empty(self.0)))
    }

    fn serialize_tuple(self, len: usize) -> Result<Self::SerializeTuple> {
        Ok(Tuple {
            py: self.0,
            items: Vec::with_capacity(len),
            variant: None,
        })
    }

    fn serialize_tuple_struct(
        self,
        _: &'static str,
        len: usize,
    ) -> Result<Self::SerializeTupleStruct> {
        self.serialize_tuple(len)
    }

    fn serialize_tuple_variant(
        self,
        _: &'static str,
        _: u32,
        variant: &'static str,
        len: usize,
    ) -> Result<Self::SerializeTupleVariant> {
        let mut tuple = self.serialize_tuple(len)?;
        tuple.variant = Some(variant);
        Ok(tuple)
    }

    fn serialize_map(self, _: Option<usize>) -> Result<Self::SerializeMap> {
        Ok(Dict {
            items: PyDict::new(self.0),
            key: None,
            variant: None,
        })
    }

    fn serialize_struct(self, _: &'static str, len: usize) -> Result<Self::SerializeStruct> {
        self.serialize_map(Some(len))
    }

    fn serialize_struct_variant(
        self,
        name: &'static str,
        _: u32,
        variant: &'static str,
        len: usize,
    ) -> Result<Self::SerializeStructVariant> {
        let mut dict = self.serialize_struct(name, len)?;
        dict.variant = Some(variant);
        Ok(dict)
    }
}

fn tagged<'py>(
    py: Python<'py>,
    variant: Option<&'static str>,
    value: Object<'py>,
) -> Result<Object<'py>> {
    let Some(variant) = variant else {
        return Ok(value);
    };
    let dict = PyDict::new(py);
    dict.set_item(variant, value)?;
    Ok(dict.into_any())
}

struct List<'py>(Bound<'py, PyList>);

impl<'py> ser::SerializeSeq for List<'py> {
    type Ok = Object<'py>;
    type Error = Error;

    fn serialize_element<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<()> {
        self.0
            .append(value.serialize(PythonSerializer(self.0.py()))?)?;
        Ok(())
    }

    fn end(self) -> Result<Self::Ok> {
        Ok(self.0.into_any())
    }
}

struct Tuple<'py> {
    py: Python<'py>,
    items: Vec<Object<'py>>,
    variant: Option<&'static str>,
}

macro_rules! tuple {
    ($($kind:ident: $element:ident),+ $(,)?) => {$(
        impl<'py> ser::$kind for Tuple<'py> {
            type Ok = Object<'py>;
            type Error = Error;

            fn $element<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<()> {
                self.items.push(value.serialize(PythonSerializer(self.py))?);
                Ok(())
            }

            fn end(self) -> Result<Self::Ok> {
                tagged(self.py, self.variant, PyTuple::new(self.py, self.items)?.into_any())
            }
        }
    )+};
}

tuple!(
    SerializeTuple: serialize_element, SerializeTupleStruct: serialize_field,
    SerializeTupleVariant: serialize_field,
);

struct Dict<'py> {
    items: Bound<'py, PyDict>,
    key: Option<Object<'py>>,
    variant: Option<&'static str>,
}

impl<'py> ser::SerializeMap for Dict<'py> {
    type Ok = Object<'py>;
    type Error = Error;

    fn serialize_key<T: Serialize + ?Sized>(&mut self, key: &T) -> Result<()> {
        self.key = Some(key.serialize(PythonSerializer(self.items.py()))?);
        Ok(())
    }

    fn serialize_value<T: Serialize + ?Sized>(&mut self, value: &T) -> Result<()> {
        let key = self
            .key
            .take()
            .ok_or_else(|| <Error as ser::Error>::custom("missing plugin map key"))?;
        self.items
            .set_item(key, value.serialize(PythonSerializer(self.items.py()))?)?;
        Ok(())
    }

    fn end(self) -> Result<Self::Ok> {
        tagged(self.items.py(), self.variant, self.items.into_any())
    }
}

macro_rules! dict {
    ($($kind:ident),+ $(,)?) => {$(
        impl<'py> ser::$kind for Dict<'py> {
            type Ok = Object<'py>;
            type Error = Error;

            fn serialize_field<T: Serialize + ?Sized>(&mut self, key: &'static str, value: &T) -> Result<()> {
                self.items.set_item(key, value.serialize(PythonSerializer(self.items.py()))?)?;
                Ok(())
            }

            fn end(self) -> Result<Self::Ok> {
                tagged(self.items.py(), self.variant, self.items.into_any())
            }
        }
    )+};
}

dict!(SerializeStruct, SerializeStructVariant);
