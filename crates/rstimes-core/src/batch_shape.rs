//! Scalar roles and strict positional column lengths, independent of containers.
/// A scalar operand or complete typed column.
pub enum Column<T> {
    /// A single value broadcast to every row.
    Scalar(T),
    /// One value per row.
    Values(Vec<T>),
}
impl<T: Copy> Column<T> {
    /// Borrow the scalar by value when this operand is broadcast.
    pub fn scalar(&self) -> Option<T> {
        match self {
            Self::Scalar(value) => Some(*value),
            Self::Values(_) => None,
        }
    }

    /// Read the operand at a validated row index.
    pub fn get(&self, row: usize) -> T {
        match self {
            Self::Scalar(value) => *value,
            Self::Values(values) => values[row],
        }
    }
    /// Report an empty positional column. A scalar can always broadcast.
    pub fn is_empty(&self) -> bool {
        matches!(self, Self::Values(values) if values.is_empty())
    }

    /// Return the length of a column operand, if any.
    pub fn len(&self) -> Option<usize> {
        match self {
            Self::Scalar(_) => None,
            Self::Values(values) => Some(values.len()),
        }
    }
}

/// Validate that non-scalar operands have a common length.
pub fn length(
    lengths: impl IntoIterator<Item = Option<usize>>,
    size: Option<usize>,
) -> Result<usize, &'static str> {
    let mut common = None;
    for length in lengths.into_iter().flatten() {
        if size.is_some() {
            return Err("omit size when any component is a collection");
        }
        if common.is_some_and(|previous| previous != length) {
            return Err(
                "all component collections must have the same length; a length-one collection is not a scalar",
            );
        }
        common = Some(length);
    }
    common
        .or(size)
        .ok_or("all-scalar factory components require size; use collections for a single row")
}
