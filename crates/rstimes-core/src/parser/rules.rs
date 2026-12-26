//! Immutable vocabulary, copy-on-write namespaces and region metadata.
use super::fields::{ParseResult, Rule, RuleLookup};
use std::{
    collections::HashMap,
    ops::{Deref, DerefMut},
    sync::{Arc, OnceLock},
};

/// A vocabulary key as exact Unicode code points.
pub type Token = Vec<u32>;
#[derive(Default, Clone)]
/// Stored token mappings and prefix-length index for one namespace.
pub struct Rules {
    /// User-visible canonical tokens.
    pub base: HashMap<Token, i32>,
    /// Expanded recognition tokens, including case variants.
    pub ext: HashMap<Token, i32>,
    index: LazyIndex,
    base_order: Vec<Token>,
}

// Copies share immutable rules until an edit detaches the changed namespace.
// No Python callback or mutable owner participates in native token lookup.
#[derive(Default, Clone)]
/// Copy-on-write owner for a vocabulary namespace.
pub struct Namespace(Arc<Rules>);

impl Deref for Namespace {
    type Target = Rules;

    fn deref(&self) -> &Rules {
        &self.0
    }
}

impl DerefMut for Namespace {
    fn deref_mut(&mut self) -> &mut Rules {
        let rules = Arc::make_mut(&mut self.0);
        rules.index.0.take();
        rules
    }
}

impl Namespace {
    /// Check whether two handles share the same immutable rules.
    pub fn shares_rules(&self, other: &Self) -> bool {
        Arc::ptr_eq(&self.0, &other.0)
    }

    /// Clear the derived recognition table before rebuilding it from canonical tokens.
    pub fn clear_recognition(&mut self) {
        self.ext.clear();
    }

    /// Remove a canonical token and its insertion-order record.
    pub fn remove_base(&mut self, key: &Token) -> bool {
        if !self.base.contains_key(key) {
            return false;
        }
        let rules = self.deref_mut();
        rules.base.remove(key);
        rules.base_order.retain(|token| token != key);
        true
    }

    /// Insert or replace a canonical token in insertion order.
    pub fn put_base(&mut self, key: Token, value: i32) {
        if !self.base.contains_key(&key) {
            self.base_order.push(key.clone());
        }
        self.base.insert(key, value);
    }
    /// Insert a recognition token and update the prefix-length index.
    pub fn put_ext(&mut self, key: Token, value: i32) {
        self.ext.insert(key, value);
    }
    /// Iterate canonical tokens in their original insertion order.
    pub fn base_entries(&self) -> impl Iterator<Item = (&Token, i32)> {
        self.base_order
            .iter()
            .filter_map(|key| self.base.get(key).map(|value| (key, *value)))
    }
}
/// An independently editable vocabulary namespace owner.
pub type Owner = Namespace;

#[derive(Clone, Copy, PartialEq, Eq)]
#[repr(usize)]
enum NamespaceId {
    Jump = 0,
    Pertain = 1,
    Utc = 2,
    Tz = 3,
    Month = 4,
    Weekday = 5,
    Hms = 6,
    Ampm = 7,
}

const SLOTS: [NamespaceId; 8] = [
    NamespaceId::Jump,
    NamespaceId::Pertain,
    NamespaceId::Utc,
    NamespaceId::Tz,
    NamespaceId::Month,
    NamespaceId::Weekday,
    NamespaceId::Hms,
    NamespaceId::Ampm,
];
#[derive(Default)]
struct LazyIndex(OnceLock<FastNamespace>);

impl Clone for LazyIndex {
    fn clone(&self) -> Self {
        Self::default()
    }
}

// Linear probing at no more than half load. Equality always compares the
// complete key, including surrogate code points from Python strings.
struct Table<V, Unit = u32> {
    pool: Vec<Unit>,
    slots: Vec<Slot<V>>,
}
#[derive(Clone, Copy, Default)]
struct Slot<V> {
    start: usize,
    len: usize,
    value: V,
}

impl<V: Copy + Default, Unit: Copy + Eq + Into<u32>> Table<V, Unit> {
    fn new(count: usize) -> Self {
        let size = (2 * count).next_power_of_two();
        Self {
            pool: Vec::new(),
            slots: vec![Slot::default(); size],
        }
    }

    fn position(&self, key: &[Unit]) -> usize {
        let hash = key.iter().fold(0x811c9dc5u32, |h, &ch| {
            (h ^ ch.into()).wrapping_mul(0x01000193)
        });
        let mask = self.slots.len() - 1;
        let mut i = (hash ^ (hash >> 16)) as usize & mask;
        loop {
            let slot = &self.slots[i];
            if slot.len == 0 || &self.pool[slot.start..slot.start + slot.len] == key {
                break;
            }
            i = (i + 1) & mask;
        }
        i
    }

    fn insert(&mut self, key: &[Unit], value: V) -> &mut V {
        let i = self.position(key);
        let slot = &mut self.slots[i];
        if slot.len == 0 {
            *slot = Slot {
                start: self.pool.len(),
                len: key.len(),
                value,
            };
            self.pool.extend_from_slice(key);
        }
        &mut slot.value
    }

    fn get(&self, key: &[Unit]) -> Option<V> {
        let slot = &self.slots[self.position(key)];
        (slot.len != 0).then_some(slot.value)
    }
}

/// Descending candidate lengths grouped by leading code point.
#[derive(Default)]
pub struct PrefixIndex(HashMap<u32, Vec<usize>>);

impl PrefixIndex {
    /// Capture only lengths, retaining no region objects or callbacks.
    pub fn new<T>(map: &HashMap<Token, T>) -> Self {
        let mut index = Self::default();
        for key in map.keys() {
            if let Some(&first) = key.first() {
                index.0.entry(first).or_default().push(key.len());
            }
        }
        for lengths in index.0.values_mut() {
            lengths.sort_unstable();
            lengths.dedup();
        }
        index
    }
    fn longest<T>(&self, input: &[u32], find: impl Fn(&[u32]) -> Option<T>) -> Option<(T, usize)> {
        let lengths = self.0.get(input.first()?)?;
        lengths[..lengths.partition_point(|&len| len <= input.len())]
            .iter()
            .rev()
            .find_map(|&len| find(&input[..len]).map(|value| (value, len)))
    }

    /// Find the longest registered prefix in the map this index was built from.
    pub fn region<T>(
        &self,
        map: &HashMap<Token, Arc<T>>,
        input: &[u32],
    ) -> Option<(Arc<T>, usize)> {
        self.longest(input, |key| map.get(key).cloned())
    }
}

struct FastNamespace {
    exact: Table<i32>,
    prefix: PrefixIndex,
}

impl Namespace {
    fn fast(&self) -> &FastNamespace {
        self.index.0.get_or_init(|| {
            let mut exact = Table::new(self.ext.len());
            for (key, &value) in &self.ext {
                exact.insert(key, value);
            }
            FastNamespace {
                exact,
                prefix: PrefixIndex::new(&self.ext),
            }
        })
    }
}

/// One fused hit. Jump may coexist with any other rule. Ambiguous non-jump
/// entries defer to the original ordered queries in the grammar.
#[derive(Default, Clone, Copy)]
pub struct Classification {
    jump: bool,
    namespace: Option<NamespaceId>,
    value: i32,
    overlapped: bool,
}

impl Classification {
    /// Unique non-jump rule for scanner dispatch, falling back to a jump alone.
    /// The outer classify result distinguishes conflicts from a missing token.
    #[inline]
    pub fn route(self) -> Option<Rule> {
        match self.namespace {
            Some(NamespaceId::Pertain) => Some(Rule::Pertain),
            Some(NamespaceId::Utc) => Some(Rule::Utc),
            Some(NamespaceId::Tz) => Some(Rule::Tz),
            Some(NamespaceId::Month) => Some(Rule::Month),
            Some(NamespaceId::Weekday) => Some(Rule::Weekday),
            Some(NamespaceId::Hms) => Some(Rule::Hms),
            Some(NamespaceId::Ampm) => Some(Rule::Ampm),
            Some(NamespaceId::Jump) | None => self.jump.then_some(Rule::Jump),
        }
    }

    #[inline]
    pub(super) fn value(self, rule: Rule) -> i32 {
        if rule == Rule::Jump {
            return i32::from(self.jump);
        }
        let hit = self.namespace == Some(namespace_id(rule));
        if rule == Rule::HmsContains {
            return i32::from(hit);
        }
        if hit { self.value } else { missing(rule) }
    }
}

struct VocabIndex(Table<Classification>);
impl VocabIndex {
    fn build(owners: &[Owner; 8]) -> Self {
        let mut table = Table::new(owners.iter().map(|owner| owner.ext.len()).sum());
        for (i, owner) in owners.iter().enumerate() {
            for (key, &value) in &owner.ext {
                let hit = table.insert(key, Classification::default());
                if i == NamespaceId::Jump as usize {
                    hit.jump = value != 0;
                } else if hit.namespace.is_some() {
                    hit.overlapped = true;
                } else {
                    hit.namespace = Some(SLOTS[i]);
                    hit.value = value;
                }
            }
        }
        Self(table)
    }

    fn classify(&self, token: &[u32]) -> Option<Classification> {
        let hit = self.0.get(token).unwrap_or_default();
        (!hit.overlapped).then_some(hit)
    }
}

/// Classify using the process-owned default vocabulary.
#[inline]
pub fn default_classify(token: &[u32]) -> Option<Classification> {
    static DEFAULT: OnceLock<VocabIndex> = OnceLock::new();
    DEFAULT
        .get_or_init(|| VocabIndex::build(defaults()))
        .classify(token)
}

/// None borrows all library owners. Custom snapshots share one immutable binding.
#[derive(Default, Clone)]
pub struct RuleOwners(Option<Arc<Custom>>);

#[derive(Clone)]
struct Custom {
    owners: [Owner; 8],
    diff_mask: u8,
}

impl Deref for RuleOwners {
    type Target = [Owner; 8];
    fn deref(&self) -> &Self::Target {
        self.0
            .as_ref()
            .map_or_else(|| defaults(), |custom| &custom.owners)
    }
}

impl From<[Owner; 8]> for RuleOwners {
    fn from(owners: [Owner; 8]) -> Self {
        let mut result = Self::default();
        for (i, owner) in owners.into_iter().enumerate() {
            result.replace(i, owner);
        }
        result
    }
}

impl RuleOwners {
    /// Commit one owner. Equal contents never imply shared identity.
    pub fn replace(&mut self, i: usize, owner: Owner) {
        if self[i].shares_rules(&owner) {
            return;
        }
        let custom = Arc::make_mut(self.0.get_or_insert_with(|| {
            Arc::new(Custom {
                owners: defaults().clone(),
                diff_mask: 0,
            })
        }));
        if owner.shares_rules(&defaults()[i]) {
            custom.diff_mask &= !(1 << i);
        } else {
            custom.diff_mask |= 1 << i;
        }
        custom.owners[i] = owner;
        if custom.diff_mask == 0 {
            self.0 = None;
        }
    }

    /// None requests ordered queries for overlapping namespaces.
    pub fn classify(&self, token: &[u32]) -> Option<Classification> {
        let mut hit = default_classify(token)?;
        let Some(custom) = &self.0 else {
            return Some(hit);
        };
        if hit
            .namespace
            .is_some_and(|id| custom.diff_mask & (1 << id as usize) != 0)
        {
            hit.namespace = None;
        }
        let mut changed = custom.diff_mask;
        while changed != 0 {
            let i = changed.trailing_zeros() as usize;
            changed &= changed - 1;
            let value = custom.owners[i].ext.get(token);
            if i == NamespaceId::Jump as usize {
                hit.jump = value.is_some_and(|&v| v != 0);
            } else if let Some(&value) = value {
                // Conflicting plugin entries retain the original ordered queries.
                if hit.namespace.is_some() {
                    return None;
                }
                hit.namespace = Some(SLOTS[i]);
                hit.value = value;
            }
        }
        Some(hit)
    }
}

/// Conservative bounds over registered keys, including unavailable regions.
#[derive(Clone, Default)]
pub struct RegionSummary {
    min_len: usize,
    max_len: usize,
    first_ascii_mask: u128,
    has_non_ascii_first: bool,
}

impl RegionSummary {
    /// Record one nonempty key measured in Unicode code points.
    pub fn include(&mut self, token: &[u32]) {
        let Some(&first) = token.first() else {
            return;
        };
        if self.min_len == 0 || token.len() < self.min_len {
            self.min_len = token.len();
        }
        self.max_len = self.max_len.max(token.len());
        if first < 128 {
            self.first_ascii_mask |= 1u128 << first;
        } else {
            self.has_non_ascii_first = true;
        }
    }

    /// Reject only impossible exact matches.
    pub fn may_match_region(&self, token: &[u32]) -> bool {
        token
            .first()
            .is_some_and(|&first| self.may_match_region_shape(token.len(), first))
    }

    /// Check a borrowed candidate before expanding it into a full key.
    pub fn may_match_region_shape(&self, length: usize, first: u32) -> bool {
        (self.min_len..=self.max_len).contains(&length)
            && if first < 128 {
                self.first_ascii_mask & (1u128 << first) != 0
            } else {
                self.has_non_ascii_first
            }
    }
}

#[derive(Clone, Debug, serde::Serialize, serde::Deserialize)]
/// Region availability and offset captured without retaining a Python object.
#[serde(deny_unknown_fields)]
pub struct NativeRegion {
    /// Canonical timezone key.
    pub key: String,
    /// Whether the timezone was available when the snapshot was captured.
    pub available: bool,
    /// Known constant UTC offset in microseconds, if any.
    pub fixed_offset_us: Option<i64>,
}

/// Immutable parser snapshot with no Python owner or callable. Vocabulary edits
/// detach the source Arc, while regional availability is captured explicitly.
#[derive(Clone)]
pub struct NativeRules {
    snapshot: Option<Arc<Snapshot>>,
    flags: (bool, bool),
}

// One allocation and one identity for the complete immutable snapshot. Its
// prefix index can never migrate to another region map.
struct Snapshot {
    owners: RuleOwners,
    summary: RegionSummary,
    prefix: OnceLock<PrefixIndex>,
    regions: HashMap<Token, Arc<NativeRegion>>,
}

/// Official plugin kwargs contain values, never interpreter addresses or Python
/// objects. This representation is rebuilt once per invocation, never per row.
#[derive(Clone, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NativeRulesData {
    /// Version of the snapshot protocol.
    pub version: u8,
    // None names the immutable table built into this same native version.
    // Some(empty) is an explicit empty table, never a request for defaults.
    /// Optional overrides of the eight compiled word tables.
    #[serde(serialize_with = "serialize_tables")]
    pub tables: [Option<Vec<(Token, i32)>>; 8],
    /// Registered exact tokens and their detached region metadata.
    pub regions: Vec<(Token, NativeRegion)>,
    /// Year-first and day-first preferences frozen together.
    pub flags: (bool, bool),
}

fn serialize_tables<T: serde::Serialize, S: serde::Serializer>(
    tables: &[T],
    serializer: S,
) -> Result<S::Ok, S::Error> {
    serializer.collect_seq(tables)
}

impl NativeRules {
    /// Capture an immutable snapshot from host-prepared namespaces and regions.
    pub fn snapshot(
        owners: [Owner; 8],
        regions: HashMap<Token, Arc<NativeRegion>>,
        flags: (bool, bool),
    ) -> Self {
        Self::from_owners(owners.into(), regions, flags)
    }

    /// Freeze controlled bindings without comparing all eight tables again.
    pub fn from_owners(
        owners: RuleOwners,
        regions: HashMap<Token, Arc<NativeRegion>>,
        flags: (bool, bool),
    ) -> Self {
        let snapshot = if regions.is_empty() && owners.0.is_none() {
            None
        } else {
            let mut summary = RegionSummary::default();
            for key in regions.keys() {
                summary.include(key);
            }
            Some(Arc::new(Snapshot {
                owners,
                regions,
                summary,
                prefix: OnceLock::new(),
            }))
        };
        Self { snapshot, flags }
    }

    /// Borrow the immutable library rules without incrementing owner counts.
    pub fn library() -> Self {
        Self {
            snapshot: None,
            flags: (true, false),
        }
    }

    fn owners(&self) -> &[Owner; 8] {
        self.snapshot
            .as_ref()
            .map_or_else(|| defaults(), |snapshot| &snapshot.owners)
    }

    /// Check the exact region candidate before hashing it.
    pub fn may_match_region(&self, token: &[u32]) -> bool {
        self.snapshot
            .as_ref()
            .is_some_and(|s| s.summary.may_match_region(token))
    }

    /// Classify a token in this immutable snapshot.
    pub fn classify(&self, token: &[u32]) -> Option<Classification> {
        match &self.snapshot {
            Some(snapshot) => snapshot.owners.classify(token),
            None => default_classify(token),
        }
    }

    fn lookup(&self, rule: Rule, token: &[u32]) -> i32 {
        namespace_value(&self.owners()[rule_namespace(rule)], rule, token)
    }
    /// Capture deterministic values for the official serde plugin boundary.
    pub fn data(&self) -> NativeRulesData {
        let tables = std::array::from_fn(|i| {
            if Arc::ptr_eq(&self.owners()[i].0, &defaults()[i].0) {
                return None;
            }
            let mut table: Vec<_> = self.owners()[i]
                .ext
                .iter()
                .map(|(key, value)| (key.clone(), *value))
                .collect();
            table.sort_unstable_by(|a, b| a.0.cmp(&b.0));
            Some(table)
        });
        let mut regions: Vec<_> = self
            .snapshot
            .iter()
            .flat_map(|snapshot| &snapshot.regions)
            .map(|(key, value)| (key.clone(), (**value).clone()))
            .collect();
        regions.sort_unstable_by(|a, b| a.0.cmp(&b.0));
        NativeRulesData {
            version: 2,
            tables,
            regions,
            flags: self.flags,
        }
    }
    /// Validate raw kwargs before native recognition can observe their values.
    pub fn from_data(data: NativeRulesData) -> ParseResult<Self> {
        if data.version != 2 {
            return Err(super::fields::ParseError::Value(
                "native parser vocabulary snapshot version must be 2".into(),
            ));
        }
        if data.tables.iter().all(Option::is_none) && data.regions.is_empty() {
            return Ok(Self {
                snapshot: None,
                flags: data.flags,
            });
        }
        let mut owners = RuleOwners::default();
        for (i, table) in data.tables.into_iter().enumerate() {
            let Some(table) = table else {
                continue;
            };
            let mut owner = Namespace::default();
            let bounds = match SLOTS[i] {
                NamespaceId::Tz => (-86399, 86399),
                NamespaceId::Month => (1, 12),
                NamespaceId::Weekday => (0, 6),
                NamespaceId::Hms => (0, 2),
                NamespaceId::Jump | NamespaceId::Pertain | NamespaceId::Utc | NamespaceId::Ampm => {
                    (0, 1)
                }
            };
            for (key, value) in table {
                if key.is_empty()
                    || key.iter().any(|&c| c > 0x10ffff)
                    || !(bounds.0..=bounds.1).contains(&value)
                    || owner.ext.insert(key, value).is_some()
                {
                    return Err(super::fields::ParseError::Value(
                        "invalid native parser vocabulary snapshot".into(),
                    ));
                }
            }
            owners.replace(i, owner);
        }
        let mut regions = HashMap::with_capacity(data.regions.len());
        for (token, region) in data.regions {
            if token.is_empty()
                || token.iter().any(|&c| c > 0x10ffff)
                || region.key.is_empty()
                || region
                    .fixed_offset_us
                    .is_some_and(|v| v.unsigned_abs() >= 86_400_000_000)
                || regions.insert(token, Arc::new(region)).is_some()
            {
                return Err(super::fields::ParseError::Value(
                    "invalid native parser region snapshot".into(),
                ));
            }
        }
        Ok(Self::from_owners(owners, regions, data.flags))
    }
}

impl RuleLookup for NativeRules {
    fn classify(&self, token: &[u32]) -> Option<Classification> {
        NativeRules::classify(self, token)
    }
    fn query(&mut self, rule: Rule, token: &[u32]) -> ParseResult<i32> {
        Ok(self.lookup(rule, token))
    }
}

impl super::core::Recognition for NativeRules {
    type Region = Arc<NativeRegion>;
    fn flags(&self) -> (bool, bool) {
        self.flags
    }
    fn has_regions(&self) -> bool {
        self.snapshot
            .as_ref()
            .is_some_and(|snapshot| !snapshot.regions.is_empty())
    }
    fn may_match_region_shape(&self, length: usize, first: u32) -> bool {
        self.snapshot
            .as_ref()
            .is_some_and(|snapshot| snapshot.summary.may_match_region_shape(length, first))
    }
    fn may_match_region(&self, token: &[u32]) -> bool {
        NativeRules::may_match_region(self, token)
    }
    fn region(&self, token: &[u32]) -> Option<Self::Region> {
        self.snapshot.as_ref()?.regions.get(token).cloned()
    }
    fn region_key(region: &Self::Region) -> &str {
        &region.key
    }
}

/// Shared formatted recognition; associated regions keep Python and worker
/// ownership separate while all directive parsing remains one native function.
pub trait FormattedRules {
    /// Regional metadata returned from prefix recognition.
    type Region: Clone;
    /// Match the longest word for a directive and return its width.
    fn word(&self, rule: Rule, input: &[u32]) -> Option<(i32, usize)>;
    /// Match an exact registered region prefix and return its width.
    fn region(&self, input: &[u32]) -> Option<(Self::Region, usize)>;
    /// Check whether a matched region was available at preparation.
    fn available(region: &Self::Region) -> bool;
}

/// Find the longest matching vocabulary word for a directive.
pub fn longest_word(owners: &[Owner; 8], rule: Rule, input: &[u32]) -> Option<(i32, usize)> {
    let owner = &owners[rule_namespace(rule)];
    let index = owner.fast();
    index.prefix.longest(input, |key| index.exact.get(key))
}

impl FormattedRules for NativeRules {
    type Region = Arc<NativeRegion>;
    fn word(&self, rule: Rule, input: &[u32]) -> Option<(i32, usize)> {
        longest_word(self.owners(), rule, input)
    }
    fn region(&self, input: &[u32]) -> Option<(Self::Region, usize)> {
        let snapshot = self.snapshot.as_ref()?;
        snapshot
            .prefix
            .get_or_init(|| PrefixIndex::new(&snapshot.regions))
            .region(&snapshot.regions, input)
    }
    fn available(region: &Self::Region) -> bool {
        region.available
    }
}

#[inline]
/// Return the table index backing a rule.
pub fn rule_namespace(rule: Rule) -> usize {
    namespace_id(rule) as usize
}

#[inline]
fn namespace_id(rule: Rule) -> NamespaceId {
    match rule {
        Rule::Jump => NamespaceId::Jump,
        Rule::Pertain => NamespaceId::Pertain,
        Rule::Utc => NamespaceId::Utc,
        Rule::Tz => NamespaceId::Tz,
        Rule::Month => NamespaceId::Month,
        Rule::Weekday => NamespaceId::Weekday,
        Rule::Hms | Rule::HmsContains => NamespaceId::Hms,
        Rule::Ampm => NamespaceId::Ampm,
    }
}
#[inline]
/// Read a token using the selected rule's missing-value convention.
pub fn namespace_value(namespace: &Namespace, rule: Rule, token: &[u32]) -> i32 {
    // A custom exact lookup needs no prefix index. Reuse an existing one
    // after formatted parsing, otherwise borrow the editable map directly.
    let value = if let Some(index) = namespace.index.0.get() {
        index.exact.get(token)
    } else if namespace.shares_rules(&defaults()[rule_namespace(rule)]) {
        namespace.fast().exact.get(token)
    } else {
        namespace.ext.get(token).copied()
    };
    if rule == Rule::HmsContains {
        i32::from(value.is_some())
    } else {
        value.unwrap_or_else(|| missing(rule))
    }
}

fn missing(rule: Rule) -> i32 {
    match rule {
        Rule::Jump | Rule::Pertain | Rule::Utc => 0,
        Rule::Tz => -100_000,
        _ => -1,
    }
}

impl RuleLookup for &NativeRules {
    fn query(&mut self, rule: Rule, token: &[u32]) -> ParseResult<i32> {
        Ok(self.lookup(rule, token))
    }
    fn classify(&self, token: &[u32]) -> Option<Classification> {
        NativeRules::classify(self, token)
    }
}
impl super::core::Recognition for &NativeRules {
    type Region = Arc<NativeRegion>;
    fn flags(&self) -> (bool, bool) {
        NativeRules::flags(self)
    }
    fn has_regions(&self) -> bool {
        NativeRules::has_regions(self)
    }
    fn may_match_region_shape(&self, length: usize, first: u32) -> bool {
        NativeRules::may_match_region_shape(self, length, first)
    }
    fn may_match_region(&self, token: &[u32]) -> bool {
        NativeRules::may_match_region(self, token)
    }
    fn region(&self, token: &[u32]) -> Option<Self::Region> {
        <NativeRules as super::core::Recognition>::region(self, token)
    }
    fn region_key(region: &Self::Region) -> &str {
        NativeRules::region_key(region)
    }
}
impl FormattedRules for &NativeRules {
    type Region = Arc<NativeRegion>;
    fn word(&self, rule: Rule, input: &[u32]) -> Option<(i32, usize)> {
        NativeRules::word(self, rule, input)
    }
    fn region(&self, input: &[u32]) -> Option<(Self::Region, usize)> {
        <NativeRules as FormattedRules>::region(self, input)
    }
    fn available(region: &Self::Region) -> bool {
        NativeRules::available(region)
    }
}
/// Read a library-default rule directly from Rust without a Configs object.
/// User configuration mutations cannot change this immutable vocabulary.
#[inline]
pub fn default_lookup(rule: Rule, token: &[u32]) -> i32 {
    namespace_value(&defaults()[rule_namespace(rule)], rule, token)
}

/// Borrow UTF-8 names directly, deriving this immutable view from the same
/// canonical Unicode rules once. User Configs edits detach their own maps and
/// never change the library defaults. This cache owns Rust data only.
pub fn default_calendar_name(token: &str, weekday: bool) -> i32 {
    static NAMES: OnceLock<[Table<i32, u8>; 2]> = OnceLock::new();
    let names = NAMES.get_or_init(|| {
        [NamespaceId::Month, NamespaceId::Weekday].map(|slot| {
            // Retain the exact declared UTF-8 spellings, without constructing
            // Unicode strings from the parser's code-point representation.
            let mut index = Table::new(defaults()[slot as usize].ext.len());
            for &(id, value, base, variants) in WORDS {
                if id == slot {
                    index.insert(base.as_bytes(), value);
                    for spelling in variants {
                        index.insert(spelling.as_bytes(), value);
                    }
                }
            }
            index
        })
    });
    names[usize::from(weekday)]
        .get(token.as_bytes())
        .unwrap_or(-1)
}

// Exact spellings in insertion order. Unicode case conversion is not the grammar.
type DefaultWord = (NamespaceId, i32, &'static str, &'static [&'static str]);
const WORDS: &[DefaultWord] = &[
    (NamespaceId::Jump, 1, "t", &["T"]),
    (NamespaceId::Jump, 1, "rd", &["RD", "Rd"]),
    (NamespaceId::Jump, 1, "of", &["OF", "Of"]),
    (NamespaceId::Jump, 1, "on", &["ON", "On"]),
    (NamespaceId::Jump, 1, ";", &[]),
    (NamespaceId::Jump, 1, "ad", &["AD", "Ad"]),
    (NamespaceId::Jump, 1, ",", &[]),
    (NamespaceId::Jump, 1, "m", &["M"]),
    (NamespaceId::Jump, 1, "日", &[]),
    (NamespaceId::Jump, 1, "/", &[]),
    (NamespaceId::Jump, 1, "nd", &["ND", "Nd"]),
    (NamespaceId::Jump, 1, "月", &[]),
    (NamespaceId::Jump, 1, "at", &["AT", "At"]),
    (NamespaceId::Jump, 1, "年", &[]),
    (NamespaceId::Jump, 1, "-", &[]),
    (NamespaceId::Jump, 1, "'", &[]),
    (NamespaceId::Jump, 1, "and", &["AND", "And"]),
    (NamespaceId::Jump, 1, " ", &[]),
    (NamespaceId::Jump, 1, "th", &["TH", "Th"]),
    (NamespaceId::Jump, 1, ".", &[]),
    (NamespaceId::Jump, 1, "st", &["ST", "St"]),
    (NamespaceId::Pertain, 1, "of", &["OF", "Of"]),
    (NamespaceId::Utc, 1, "gmt", &["GMT", "Gmt"]),
    (NamespaceId::Utc, 1, "z", &["Z"]),
    (NamespaceId::Utc, 1, "utc", &["UTC", "Utc"]),
    (NamespaceId::Month, 1, "jan", &["JAN", "Jan"]),
    (NamespaceId::Month, 1, "january", &["JANUARY", "January"]),
    (NamespaceId::Month, 1, "januar", &["JANUAR", "Januar"]),
    (NamespaceId::Month, 1, "janvier", &["JANVIER", "Janvier"]),
    (NamespaceId::Month, 1, "gennaio", &["GENNAIO", "Gennaio"]),
    (NamespaceId::Month, 1, "enero", &["ENERO", "Enero"]),
    (NamespaceId::Month, 1, "janeiro", &["JANEIRO", "Janeiro"]),
    (NamespaceId::Month, 1, "januari", &["JANUARI", "Januari"]),
    (NamespaceId::Month, 1, "stycznia", &["STYCZNIA", "Stycznia"]),
    (NamespaceId::Month, 1, "ocak", &["OCAK", "Ocak"]),
    (NamespaceId::Month, 1, "一月", &[]),
    (NamespaceId::Month, 2, "feb", &["FEB", "Feb"]),
    (NamespaceId::Month, 2, "february", &["FEBRUARY", "February"]),
    (NamespaceId::Month, 2, "februar", &["FEBRUAR", "Februar"]),
    (NamespaceId::Month, 2, "février", &["FÉVRIER", "Février"]),
    (NamespaceId::Month, 2, "febbraio", &["FEBBRAIO", "Febbraio"]),
    (NamespaceId::Month, 2, "febrero", &["FEBRERO", "Febrero"]),
    (
        NamespaceId::Month,
        2,
        "fevereiro",
        &["FEVEREIRO", "Fevereiro"],
    ),
    (NamespaceId::Month, 2, "februari", &["FEBRUARI", "Februari"]),
    (NamespaceId::Month, 2, "lutego", &["LUTEGO", "Lutego"]),
    (NamespaceId::Month, 2, "şubat", &["ŞUBAT", "Şubat"]),
    (NamespaceId::Month, 2, "二月", &[]),
    (NamespaceId::Month, 2, "febr", &["FEBR", "Febr"]),
    (NamespaceId::Month, 3, "mar", &["MAR", "Mar"]),
    (NamespaceId::Month, 3, "march", &["MARCH", "March"]),
    (NamespaceId::Month, 3, "märz", &["MÄRZ", "März"]),
    (NamespaceId::Month, 3, "mars", &["MARS", "Mars"]),
    (NamespaceId::Month, 3, "marzo", &["MARZO", "Marzo"]),
    (NamespaceId::Month, 3, "março", &["MARÇO", "Março"]),
    (NamespaceId::Month, 3, "maart", &["MAART", "Maart"]),
    (NamespaceId::Month, 3, "marca", &["MARCA", "Marca"]),
    (NamespaceId::Month, 3, "mart", &["MART", "Mart"]),
    (NamespaceId::Month, 3, "三月", &[]),
    (NamespaceId::Month, 4, "apr", &["APR", "Apr"]),
    (NamespaceId::Month, 4, "april", &["APRIL", "April"]),
    (NamespaceId::Month, 4, "avril", &["AVRIL", "Avril"]),
    (NamespaceId::Month, 4, "aprile", &["APRILE", "Aprile"]),
    (NamespaceId::Month, 4, "abril", &["ABRIL", "Abril"]),
    (NamespaceId::Month, 4, "kwietnia", &["KWIETNIA", "Kwietnia"]),
    (NamespaceId::Month, 4, "nisan", &["NISAN", "Nisan"]),
    (NamespaceId::Month, 4, "四月", &[]),
    (NamespaceId::Month, 5, "may", &["MAY", "May"]),
    (NamespaceId::Month, 5, "mai", &["MAI", "Mai"]),
    (NamespaceId::Month, 5, "maggio", &["MAGGIO", "Maggio"]),
    (NamespaceId::Month, 5, "mayo", &["MAYO", "Mayo"]),
    (NamespaceId::Month, 5, "maio", &["MAIO", "Maio"]),
    (NamespaceId::Month, 5, "mei", &["MEI", "Mei"]),
    (NamespaceId::Month, 5, "maj", &["MAJ", "Maj"]),
    (NamespaceId::Month, 5, "maja", &["MAJA", "Maja"]),
    (NamespaceId::Month, 5, "mayıs", &["MAYIS", "Mayıs"]),
    (NamespaceId::Month, 5, "五月", &[]),
    (NamespaceId::Month, 6, "jun", &["JUN", "Jun"]),
    (NamespaceId::Month, 6, "june", &["JUNE", "June"]),
    (NamespaceId::Month, 6, "juni", &["JUNI", "Juni"]),
    (NamespaceId::Month, 6, "juin", &["JUIN", "Juin"]),
    (NamespaceId::Month, 6, "giugno", &["GIUGNO", "Giugno"]),
    (NamespaceId::Month, 6, "junio", &["JUNIO", "Junio"]),
    (NamespaceId::Month, 6, "junho", &["JUNHO", "Junho"]),
    (NamespaceId::Month, 6, "czerwca", &["CZERWCA", "Czerwca"]),
    (NamespaceId::Month, 6, "haziran", &["HAZIRAN", "Haziran"]),
    (NamespaceId::Month, 6, "六月", &[]),
    (NamespaceId::Month, 7, "jul", &["JUL", "Jul"]),
    (NamespaceId::Month, 7, "july", &["JULY", "July"]),
    (NamespaceId::Month, 7, "juli", &["JULI", "Juli"]),
    (NamespaceId::Month, 7, "juillet", &["JUILLET", "Juillet"]),
    (NamespaceId::Month, 7, "luglio", &["LUGLIO", "Luglio"]),
    (NamespaceId::Month, 7, "julio", &["JULIO", "Julio"]),
    (NamespaceId::Month, 7, "julho", &["JULHO", "Julho"]),
    (NamespaceId::Month, 7, "lipca", &["LIPCA", "Lipca"]),
    (NamespaceId::Month, 7, "temmuz", &["TEMMUZ", "Temmuz"]),
    (NamespaceId::Month, 7, "七月", &[]),
    (NamespaceId::Month, 8, "aug", &["AUG", "Aug"]),
    (NamespaceId::Month, 8, "august", &["AUGUST", "August"]),
    (NamespaceId::Month, 8, "août", &["AOÛT", "Août"]),
    (NamespaceId::Month, 8, "agosto", &["AGOSTO", "Agosto"]),
    (NamespaceId::Month, 8, "augustus", &["AUGUSTUS", "Augustus"]),
    (NamespaceId::Month, 8, "augusti", &["AUGUSTI", "Augusti"]),
    (NamespaceId::Month, 8, "sierpnia", &["SIERPNIA", "Sierpnia"]),
    (NamespaceId::Month, 8, "ağustos", &["AĞUSTOS", "Ağustos"]),
    (NamespaceId::Month, 8, "八月", &[]),
    (NamespaceId::Month, 9, "sep", &["SEP", "Sep"]),
    (
        NamespaceId::Month,
        9,
        "september",
        &["SEPTEMBER", "September"],
    ),
    (
        NamespaceId::Month,
        9,
        "septembre",
        &["SEPTEMBRE", "Septembre"],
    ),
    (
        NamespaceId::Month,
        9,
        "settembre",
        &["SETTEMBRE", "Settembre"],
    ),
    (
        NamespaceId::Month,
        9,
        "septiembre",
        &["SEPTIEMBRE", "Septiembre"],
    ),
    (NamespaceId::Month, 9, "setembro", &["SETEMBRO", "Setembro"]),
    (NamespaceId::Month, 9, "września", &["WRZEŚNIA", "Września"]),
    (NamespaceId::Month, 9, "eylül", &["EYLÜL", "Eylül"]),
    (NamespaceId::Month, 9, "九月", &[]),
    (NamespaceId::Month, 9, "sept", &["SEPT", "Sept"]),
    (NamespaceId::Month, 10, "oct", &["OCT", "Oct"]),
    (NamespaceId::Month, 10, "october", &["OCTOBER", "October"]),
    (NamespaceId::Month, 10, "oktober", &["OKTOBER", "Oktober"]),
    (NamespaceId::Month, 10, "octobre", &["OCTOBRE", "Octobre"]),
    (NamespaceId::Month, 10, "ottobre", &["OTTOBRE", "Ottobre"]),
    (NamespaceId::Month, 10, "octubre", &["OCTUBRE", "Octubre"]),
    (NamespaceId::Month, 10, "outubro", &["OUTUBRO", "Outubro"]),
    (
        NamespaceId::Month,
        10,
        "października",
        &["PAŹDZIERNIKA", "Października"],
    ),
    (NamespaceId::Month, 10, "ekim", &["EKIM", "Ekim"]),
    (NamespaceId::Month, 10, "十月", &[]),
    (NamespaceId::Month, 11, "nov", &["NOV", "Nov"]),
    (
        NamespaceId::Month,
        11,
        "november",
        &["NOVEMBER", "November"],
    ),
    (
        NamespaceId::Month,
        11,
        "novembre",
        &["NOVEMBRE", "Novembre"],
    ),
    (
        NamespaceId::Month,
        11,
        "noviembre",
        &["NOVIEMBRE", "Noviembre"],
    ),
    (
        NamespaceId::Month,
        11,
        "novembro",
        &["NOVEMBRO", "Novembro"],
    ),
    (
        NamespaceId::Month,
        11,
        "listopada",
        &["LISTOPADA", "Listopada"],
    ),
    (NamespaceId::Month, 11, "kasım", &["KASIM", "Kasım"]),
    (NamespaceId::Month, 11, "十一月", &[]),
    (NamespaceId::Month, 12, "dec", &["DEC", "Dec"]),
    (
        NamespaceId::Month,
        12,
        "december",
        &["DECEMBER", "December"],
    ),
    (
        NamespaceId::Month,
        12,
        "dezember",
        &["DEZEMBER", "Dezember"],
    ),
    (
        NamespaceId::Month,
        12,
        "décembre",
        &["DÉCEMBRE", "Décembre"],
    ),
    (
        NamespaceId::Month,
        12,
        "dicembre",
        &["DICEMBRE", "Dicembre"],
    ),
    (
        NamespaceId::Month,
        12,
        "diciembre",
        &["DICIEMBRE", "Diciembre"],
    ),
    (
        NamespaceId::Month,
        12,
        "dezembro",
        &["DEZEMBRO", "Dezembro"],
    ),
    (NamespaceId::Month, 12, "grudnia", &["GRUDNIA", "Grudnia"]),
    (NamespaceId::Month, 12, "aralık", &["ARALIK", "Aralık"]),
    (NamespaceId::Month, 12, "十二月", &[]),
    (NamespaceId::Weekday, 0, "mon", &["MON", "Mon"]),
    (NamespaceId::Weekday, 0, "monday", &["MONDAY", "Monday"]),
    (NamespaceId::Weekday, 0, "montag", &["MONTAG", "Montag"]),
    (NamespaceId::Weekday, 0, "lundi", &["LUNDI", "Lundi"]),
    (NamespaceId::Weekday, 0, "lunedì", &["LUNEDÌ", "Lunedì"]),
    (NamespaceId::Weekday, 0, "lunes", &["LUNES", "Lunes"]),
    (NamespaceId::Weekday, 0, "maandag", &["MAANDAG", "Maandag"]),
    (NamespaceId::Weekday, 0, "måndag", &["MÅNDAG", "Måndag"]),
    (
        NamespaceId::Weekday,
        0,
        "poniedziałek",
        &["PONIEDZIAŁEK", "Poniedziałek"],
    ),
    (
        NamespaceId::Weekday,
        0,
        "pazartesi",
        &["PAZARTESI", "Pazartesi"],
    ),
    (NamespaceId::Weekday, 0, "星期一", &[]),
    (NamespaceId::Weekday, 0, "周一", &[]),
    (NamespaceId::Weekday, 1, "tue", &["TUE", "Tue"]),
    (NamespaceId::Weekday, 1, "tuesday", &["TUESDAY", "Tuesday"]),
    (
        NamespaceId::Weekday,
        1,
        "dienstag",
        &["DIENSTAG", "Dienstag"],
    ),
    (NamespaceId::Weekday, 1, "mardi", &["MARDI", "Mardi"]),
    (NamespaceId::Weekday, 1, "martedì", &["MARTEDÌ", "Martedì"]),
    (NamespaceId::Weekday, 1, "martes", &["MARTES", "Martes"]),
    (NamespaceId::Weekday, 1, "dinsdag", &["DINSDAG", "Dinsdag"]),
    (NamespaceId::Weekday, 1, "tisdag", &["TISDAG", "Tisdag"]),
    (NamespaceId::Weekday, 1, "wtorek", &["WTOREK", "Wtorek"]),
    (NamespaceId::Weekday, 1, "salı", &["SALI", "Salı"]),
    (NamespaceId::Weekday, 1, "星期二", &[]),
    (NamespaceId::Weekday, 1, "周二", &[]),
    (NamespaceId::Weekday, 2, "wed", &["WED", "Wed"]),
    (
        NamespaceId::Weekday,
        2,
        "wednesday",
        &["WEDNESDAY", "Wednesday"],
    ),
    (
        NamespaceId::Weekday,
        2,
        "mittwoch",
        &["MITTWOCH", "Mittwoch"],
    ),
    (
        NamespaceId::Weekday,
        2,
        "mercredi",
        &["MERCREDI", "Mercredi"],
    ),
    (
        NamespaceId::Weekday,
        2,
        "mercoledì",
        &["MERCOLEDÌ", "Mercoledì"],
    ),
    (
        NamespaceId::Weekday,
        2,
        "miércoles",
        &["MIÉRCOLES", "Miércoles"],
    ),
    (
        NamespaceId::Weekday,
        2,
        "woensdag",
        &["WOENSDAG", "Woensdag"],
    ),
    (NamespaceId::Weekday, 2, "onsdag", &["ONSDAG", "Onsdag"]),
    (NamespaceId::Weekday, 2, "środa", &["ŚRODA", "Środa"]),
    (
        NamespaceId::Weekday,
        2,
        "çarşamba",
        &["ÇARŞAMBA", "Çarşamba"],
    ),
    (NamespaceId::Weekday, 2, "星期三", &[]),
    (NamespaceId::Weekday, 2, "周三", &[]),
    (NamespaceId::Weekday, 3, "thu", &["THU", "Thu"]),
    (
        NamespaceId::Weekday,
        3,
        "thursday",
        &["THURSDAY", "Thursday"],
    ),
    (
        NamespaceId::Weekday,
        3,
        "donnerstag",
        &["DONNERSTAG", "Donnerstag"],
    ),
    (NamespaceId::Weekday, 3, "jeudi", &["JEUDI", "Jeudi"]),
    (NamespaceId::Weekday, 3, "giovedì", &["GIOVEDÌ", "Giovedì"]),
    (NamespaceId::Weekday, 3, "jueves", &["JUEVES", "Jueves"]),
    (
        NamespaceId::Weekday,
        3,
        "donderdag",
        &["DONDERDAG", "Donderdag"],
    ),
    (NamespaceId::Weekday, 3, "torsdag", &["TORSDAG", "Torsdag"]),
    (
        NamespaceId::Weekday,
        3,
        "czwartek",
        &["CZWARTEK", "Czwartek"],
    ),
    (
        NamespaceId::Weekday,
        3,
        "perşembe",
        &["PERŞEMBE", "Perşembe"],
    ),
    (NamespaceId::Weekday, 3, "星期四", &[]),
    (NamespaceId::Weekday, 3, "周四", &[]),
    (NamespaceId::Weekday, 4, "fri", &["FRI", "Fri"]),
    (NamespaceId::Weekday, 4, "friday", &["FRIDAY", "Friday"]),
    (NamespaceId::Weekday, 4, "freitag", &["FREITAG", "Freitag"]),
    (
        NamespaceId::Weekday,
        4,
        "vendredi",
        &["VENDREDI", "Vendredi"],
    ),
    (NamespaceId::Weekday, 4, "venerdì", &["VENERDÌ", "Venerdì"]),
    (NamespaceId::Weekday, 4, "viernes", &["VIERNES", "Viernes"]),
    (NamespaceId::Weekday, 4, "vrijdag", &["VRIJDAG", "Vrijdag"]),
    (NamespaceId::Weekday, 4, "fredag", &["FREDAG", "Fredag"]),
    (NamespaceId::Weekday, 4, "piątek", &["PIĄTEK", "Piątek"]),
    (NamespaceId::Weekday, 4, "cuma", &["CUMA", "Cuma"]),
    (NamespaceId::Weekday, 4, "星期五", &[]),
    (NamespaceId::Weekday, 4, "周五", &[]),
    (NamespaceId::Weekday, 5, "sat", &["SAT", "Sat"]),
    (
        NamespaceId::Weekday,
        5,
        "saturday",
        &["SATURDAY", "Saturday"],
    ),
    (NamespaceId::Weekday, 5, "samstag", &["SAMSTAG", "Samstag"]),
    (NamespaceId::Weekday, 5, "samedi", &["SAMEDI", "Samedi"]),
    (NamespaceId::Weekday, 5, "sabato", &["SABATO", "Sabato"]),
    (NamespaceId::Weekday, 5, "sábado", &["SÁBADO", "Sábado"]),
    (
        NamespaceId::Weekday,
        5,
        "zaterdag",
        &["ZATERDAG", "Zaterdag"],
    ),
    (NamespaceId::Weekday, 5, "lördag", &["LÖRDAG", "Lördag"]),
    (NamespaceId::Weekday, 5, "sobota", &["SOBOTA", "Sobota"]),
    (
        NamespaceId::Weekday,
        5,
        "cumartesi",
        &["CUMARTESI", "Cumartesi"],
    ),
    (NamespaceId::Weekday, 5, "星期六", &[]),
    (NamespaceId::Weekday, 5, "周六", &[]),
    (NamespaceId::Weekday, 6, "sun", &["SUN", "Sun"]),
    (NamespaceId::Weekday, 6, "sunday", &["SUNDAY", "Sunday"]),
    (NamespaceId::Weekday, 6, "sonntag", &["SONNTAG", "Sonntag"]),
    (
        NamespaceId::Weekday,
        6,
        "dimanche",
        &["DIMANCHE", "Dimanche"],
    ),
    (
        NamespaceId::Weekday,
        6,
        "domenica",
        &["DOMENICA", "Domenica"],
    ),
    (NamespaceId::Weekday, 6, "domingo", &["DOMINGO", "Domingo"]),
    (NamespaceId::Weekday, 6, "zondag", &["ZONDAG", "Zondag"]),
    (NamespaceId::Weekday, 6, "söndag", &["SÖNDAG", "Söndag"]),
    (
        NamespaceId::Weekday,
        6,
        "niedziela",
        &["NIEDZIELA", "Niedziela"],
    ),
    (NamespaceId::Weekday, 6, "pazar", &["PAZAR", "Pazar"]),
    (NamespaceId::Weekday, 6, "星期日", &[]),
    (NamespaceId::Weekday, 6, "周日", &[]),
    (NamespaceId::Hms, 0, "h", &["H"]),
    (NamespaceId::Hms, 0, "hour", &["HOUR", "Hour"]),
    (NamespaceId::Hms, 0, "stunde", &["STUNDE", "Stunde"]),
    (NamespaceId::Hms, 0, "heure", &["HEURE", "Heure"]),
    (NamespaceId::Hms, 0, "ora", &["ORA", "Ora"]),
    (NamespaceId::Hms, 0, "hora", &["HORA", "Hora"]),
    (NamespaceId::Hms, 0, "uur", &["UUR", "Uur"]),
    (NamespaceId::Hms, 0, "timme", &["TIMME", "Timme"]),
    (NamespaceId::Hms, 0, "godzina", &["GODZINA", "Godzina"]),
    (NamespaceId::Hms, 0, "saat", &["SAAT", "Saat"]),
    (NamespaceId::Hms, 0, "时", &[]),
    (NamespaceId::Hms, 0, "hr", &["HR", "Hr"]),
    (NamespaceId::Hms, 0, "hours", &["HOURS", "Hours"]),
    (NamespaceId::Hms, 0, "stunden", &["STUNDEN", "Stunden"]),
    (NamespaceId::Hms, 0, "heures", &["HEURES", "Heures"]),
    (NamespaceId::Hms, 0, "ore", &["ORE", "Ore"]),
    (NamespaceId::Hms, 0, "horas", &["HORAS", "Horas"]),
    (NamespaceId::Hms, 0, "uren", &["UREN", "Uren"]),
    (NamespaceId::Hms, 0, "timmar", &["TIMMAR", "Timmar"]),
    (NamespaceId::Hms, 0, "godziny", &["GODZINY", "Godziny"]),
    (NamespaceId::Hms, 0, "saatler", &["SAATLER", "Saatler"]),
    (NamespaceId::Hms, 0, "小时", &[]),
    (NamespaceId::Hms, 1, "m", &["M"]),
    (NamespaceId::Hms, 1, "minute", &["MINUTE", "Minute"]),
    (NamespaceId::Hms, 1, "minuto", &["MINUTO", "Minuto"]),
    (NamespaceId::Hms, 1, "minuut", &["MINUUT", "Minuut"]),
    (NamespaceId::Hms, 1, "minut", &["MINUT", "Minut"]),
    (NamespaceId::Hms, 1, "minuta", &["MINUTA", "Minuta"]),
    (NamespaceId::Hms, 1, "dakika", &["DAKIKA", "Dakika"]),
    (NamespaceId::Hms, 1, "分", &[]),
    (NamespaceId::Hms, 1, "min", &["MIN", "Min"]),
    (NamespaceId::Hms, 1, "minutes", &["MINUTES", "Minutes"]),
    (NamespaceId::Hms, 1, "minuten", &["MINUTEN", "Minuten"]),
    (NamespaceId::Hms, 1, "minuti", &["MINUTI", "Minuti"]),
    (NamespaceId::Hms, 1, "minutos", &["MINUTOS", "Minutos"]),
    (NamespaceId::Hms, 1, "minuter", &["MINUTER", "Minuter"]),
    (NamespaceId::Hms, 1, "minuty", &["MINUTY", "Minuty"]),
    (
        NamespaceId::Hms,
        1,
        "dakikalar",
        &["DAKIKALAR", "Dakikalar"],
    ),
    (NamespaceId::Hms, 1, "分钟", &[]),
    (NamespaceId::Hms, 2, "s", &["S"]),
    (NamespaceId::Hms, 2, "second", &["SECOND", "Second"]),
    (NamespaceId::Hms, 2, "sekunde", &["SEKUNDE", "Sekunde"]),
    (NamespaceId::Hms, 2, "seconde", &["SECONDE", "Seconde"]),
    (NamespaceId::Hms, 2, "secondo", &["SECONDO", "Secondo"]),
    (NamespaceId::Hms, 2, "segundo", &["SEGUNDO", "Segundo"]),
    (NamespaceId::Hms, 2, "sekund", &["SEKUND", "Sekund"]),
    (NamespaceId::Hms, 2, "sekunda", &["SEKUNDA", "Sekunda"]),
    (NamespaceId::Hms, 2, "saniye", &["SANIYE", "Saniye"]),
    (NamespaceId::Hms, 2, "秒", &[]),
    (NamespaceId::Hms, 2, "sec", &["SEC", "Sec"]),
    (NamespaceId::Hms, 2, "seconds", &["SECONDS", "Seconds"]),
    (NamespaceId::Hms, 2, "sekunden", &["SEKUNDEN", "Sekunden"]),
    (NamespaceId::Hms, 2, "secondes", &["SECONDES", "Secondes"]),
    (NamespaceId::Hms, 2, "secondi", &["SECONDI", "Secondi"]),
    (NamespaceId::Hms, 2, "segundos", &["SEGUNDOS", "Segundos"]),
    (NamespaceId::Hms, 2, "seconden", &["SECONDEN", "Seconden"]),
    (NamespaceId::Hms, 2, "sekunder", &["SEKUNDER", "Sekunder"]),
    (NamespaceId::Hms, 2, "sekundy", &["SEKUNDY", "Sekundy"]),
    (
        NamespaceId::Hms,
        2,
        "saniyeler",
        &["SANIYELER", "Saniyeler"],
    ),
    (NamespaceId::Hms, 0, "godzin", &["GODZIN", "Godzin"]),
    (NamespaceId::Ampm, 0, "a", &["A"]),
    (NamespaceId::Ampm, 0, "am", &["AM", "Am"]),
    (NamespaceId::Ampm, 0, "morning", &["MORNING", "Morning"]),
    (NamespaceId::Ampm, 0, "morgen", &["MORGEN", "Morgen"]),
    (NamespaceId::Ampm, 0, "mattina", &["MATTINA", "Mattina"]),
    (NamespaceId::Ampm, 0, "mañana", &["MAÑANA", "Mañana"]),
    (NamespaceId::Ampm, 0, "manhã", &["MANHÃ", "Manhã"]),
    (NamespaceId::Ampm, 0, "ochtend", &["OCHTEND", "Ochtend"]),
    (NamespaceId::Ampm, 0, "morgon", &["MORGON", "Morgon"]),
    (NamespaceId::Ampm, 0, "rano", &["RANO", "Rano"]),
    (NamespaceId::Ampm, 0, "sabah", &["SABAH", "Sabah"]),
    (NamespaceId::Ampm, 0, "上午", &[]),
    (NamespaceId::Ampm, 1, "p", &["P"]),
    (NamespaceId::Ampm, 1, "pm", &["PM", "Pm"]),
    (
        NamespaceId::Ampm,
        1,
        "afternoon",
        &["AFTERNOON", "Afternoon"],
    ),
    (
        NamespaceId::Ampm,
        1,
        "nachmittag",
        &["NACHMITTAG", "Nachmittag"],
    ),
    (
        NamespaceId::Ampm,
        1,
        "pomeriggio",
        &["POMERIGGIO", "Pomeriggio"],
    ),
    (NamespaceId::Ampm, 1, "tarde", &["TARDE", "Tarde"]),
    (NamespaceId::Ampm, 1, "middag", &["MIDDAG", "Middag"]),
    (
        NamespaceId::Ampm,
        1,
        "eftermiddag",
        &["EFTERMIDDAG", "Eftermiddag"],
    ),
    (
        NamespaceId::Ampm,
        1,
        "popołudnie",
        &["POPOŁUDNIE", "Popołudnie"],
    ),
    (NamespaceId::Ampm, 1, "öğleden", &["ÖĞLEDEN", "Öğleden"]),
    (NamespaceId::Ampm, 1, "下午", &[]),
];

/// Borrow the immutable default vocabulary.
pub fn defaults() -> &'static [Namespace; 8] {
    static DEFAULTS: OnceLock<[Namespace; 8]> = OnceLock::new();
    DEFAULTS.get_or_init(|| {
        let mut all: [Namespace; 8] = std::array::from_fn(|_| Namespace::default());
        for &(id, value, base, variants) in WORDS {
            let owner = &mut all[id as usize];
            let token: Token = base.chars().map(u32::from).collect();
            owner.put_base(token.clone(), value);
            owner.put_ext(token, value);
            for spelling in variants {
                owner.put_ext(spelling.chars().map(u32::from).collect(), value);
            }
        }
        all
    })
}

#[test]
fn default_vocabulary_snapshot() {
    // Frozen from the original put_base / put_ext stream. The first spelling
    // is both the canonical key and the first recognition key.
    let snapshot = r#"0|1|t|T|
0|1|rd|RD|Rd|
0|1|of|OF|Of|
0|1|on|ON|On|
0|1|;|
0|1|ad|AD|Ad|
0|1|,|
0|1|m|M|
0|1|日|
0|1|/|
0|1|nd|ND|Nd|
0|1|月|
0|1|at|AT|At|
0|1|年|
0|1|-|
0|1|'|
0|1|and|AND|And|
0|1| |
0|1|th|TH|Th|
0|1|.|
0|1|st|ST|St|
1|1|of|OF|Of|
2|1|gmt|GMT|Gmt|
2|1|z|Z|
2|1|utc|UTC|Utc|
4|1|jan|JAN|Jan|
4|1|january|JANUARY|January|
4|1|januar|JANUAR|Januar|
4|1|janvier|JANVIER|Janvier|
4|1|gennaio|GENNAIO|Gennaio|
4|1|enero|ENERO|Enero|
4|1|janeiro|JANEIRO|Janeiro|
4|1|januari|JANUARI|Januari|
4|1|stycznia|STYCZNIA|Stycznia|
4|1|ocak|OCAK|Ocak|
4|1|一月|
4|2|feb|FEB|Feb|
4|2|february|FEBRUARY|February|
4|2|februar|FEBRUAR|Februar|
4|2|février|FÉVRIER|Février|
4|2|febbraio|FEBBRAIO|Febbraio|
4|2|febrero|FEBRERO|Febrero|
4|2|fevereiro|FEVEREIRO|Fevereiro|
4|2|februari|FEBRUARI|Februari|
4|2|lutego|LUTEGO|Lutego|
4|2|şubat|ŞUBAT|Şubat|
4|2|二月|
4|2|febr|FEBR|Febr|
4|3|mar|MAR|Mar|
4|3|march|MARCH|March|
4|3|märz|MÄRZ|März|
4|3|mars|MARS|Mars|
4|3|marzo|MARZO|Marzo|
4|3|março|MARÇO|Março|
4|3|maart|MAART|Maart|
4|3|marca|MARCA|Marca|
4|3|mart|MART|Mart|
4|3|三月|
4|4|apr|APR|Apr|
4|4|april|APRIL|April|
4|4|avril|AVRIL|Avril|
4|4|aprile|APRILE|Aprile|
4|4|abril|ABRIL|Abril|
4|4|kwietnia|KWIETNIA|Kwietnia|
4|4|nisan|NISAN|Nisan|
4|4|四月|
4|5|may|MAY|May|
4|5|mai|MAI|Mai|
4|5|maggio|MAGGIO|Maggio|
4|5|mayo|MAYO|Mayo|
4|5|maio|MAIO|Maio|
4|5|mei|MEI|Mei|
4|5|maj|MAJ|Maj|
4|5|maja|MAJA|Maja|
4|5|mayıs|MAYIS|Mayıs|
4|5|五月|
4|6|jun|JUN|Jun|
4|6|june|JUNE|June|
4|6|juni|JUNI|Juni|
4|6|juin|JUIN|Juin|
4|6|giugno|GIUGNO|Giugno|
4|6|junio|JUNIO|Junio|
4|6|junho|JUNHO|Junho|
4|6|czerwca|CZERWCA|Czerwca|
4|6|haziran|HAZIRAN|Haziran|
4|6|六月|
4|7|jul|JUL|Jul|
4|7|july|JULY|July|
4|7|juli|JULI|Juli|
4|7|juillet|JUILLET|Juillet|
4|7|luglio|LUGLIO|Luglio|
4|7|julio|JULIO|Julio|
4|7|julho|JULHO|Julho|
4|7|lipca|LIPCA|Lipca|
4|7|temmuz|TEMMUZ|Temmuz|
4|7|七月|
4|8|aug|AUG|Aug|
4|8|august|AUGUST|August|
4|8|août|AOÛT|Août|
4|8|agosto|AGOSTO|Agosto|
4|8|augustus|AUGUSTUS|Augustus|
4|8|augusti|AUGUSTI|Augusti|
4|8|sierpnia|SIERPNIA|Sierpnia|
4|8|ağustos|AĞUSTOS|Ağustos|
4|8|八月|
4|9|sep|SEP|Sep|
4|9|september|SEPTEMBER|September|
4|9|septembre|SEPTEMBRE|Septembre|
4|9|settembre|SETTEMBRE|Settembre|
4|9|septiembre|SEPTIEMBRE|Septiembre|
4|9|setembro|SETEMBRO|Setembro|
4|9|września|WRZEŚNIA|Września|
4|9|eylül|EYLÜL|Eylül|
4|9|九月|
4|9|sept|SEPT|Sept|
4|10|oct|OCT|Oct|
4|10|october|OCTOBER|October|
4|10|oktober|OKTOBER|Oktober|
4|10|octobre|OCTOBRE|Octobre|
4|10|ottobre|OTTOBRE|Ottobre|
4|10|octubre|OCTUBRE|Octubre|
4|10|outubro|OUTUBRO|Outubro|
4|10|października|PAŹDZIERNIKA|Października|
4|10|ekim|EKIM|Ekim|
4|10|十月|
4|11|nov|NOV|Nov|
4|11|november|NOVEMBER|November|
4|11|novembre|NOVEMBRE|Novembre|
4|11|noviembre|NOVIEMBRE|Noviembre|
4|11|novembro|NOVEMBRO|Novembro|
4|11|listopada|LISTOPADA|Listopada|
4|11|kasım|KASIM|Kasım|
4|11|十一月|
4|12|dec|DEC|Dec|
4|12|december|DECEMBER|December|
4|12|dezember|DEZEMBER|Dezember|
4|12|décembre|DÉCEMBRE|Décembre|
4|12|dicembre|DICEMBRE|Dicembre|
4|12|diciembre|DICIEMBRE|Diciembre|
4|12|dezembro|DEZEMBRO|Dezembro|
4|12|grudnia|GRUDNIA|Grudnia|
4|12|aralık|ARALIK|Aralık|
4|12|十二月|
5|0|mon|MON|Mon|
5|0|monday|MONDAY|Monday|
5|0|montag|MONTAG|Montag|
5|0|lundi|LUNDI|Lundi|
5|0|lunedì|LUNEDÌ|Lunedì|
5|0|lunes|LUNES|Lunes|
5|0|maandag|MAANDAG|Maandag|
5|0|måndag|MÅNDAG|Måndag|
5|0|poniedziałek|PONIEDZIAŁEK|Poniedziałek|
5|0|pazartesi|PAZARTESI|Pazartesi|
5|0|星期一|
5|0|周一|
5|1|tue|TUE|Tue|
5|1|tuesday|TUESDAY|Tuesday|
5|1|dienstag|DIENSTAG|Dienstag|
5|1|mardi|MARDI|Mardi|
5|1|martedì|MARTEDÌ|Martedì|
5|1|martes|MARTES|Martes|
5|1|dinsdag|DINSDAG|Dinsdag|
5|1|tisdag|TISDAG|Tisdag|
5|1|wtorek|WTOREK|Wtorek|
5|1|salı|SALI|Salı|
5|1|星期二|
5|1|周二|
5|2|wed|WED|Wed|
5|2|wednesday|WEDNESDAY|Wednesday|
5|2|mittwoch|MITTWOCH|Mittwoch|
5|2|mercredi|MERCREDI|Mercredi|
5|2|mercoledì|MERCOLEDÌ|Mercoledì|
5|2|miércoles|MIÉRCOLES|Miércoles|
5|2|woensdag|WOENSDAG|Woensdag|
5|2|onsdag|ONSDAG|Onsdag|
5|2|środa|ŚRODA|Środa|
5|2|çarşamba|ÇARŞAMBA|Çarşamba|
5|2|星期三|
5|2|周三|
5|3|thu|THU|Thu|
5|3|thursday|THURSDAY|Thursday|
5|3|donnerstag|DONNERSTAG|Donnerstag|
5|3|jeudi|JEUDI|Jeudi|
5|3|giovedì|GIOVEDÌ|Giovedì|
5|3|jueves|JUEVES|Jueves|
5|3|donderdag|DONDERDAG|Donderdag|
5|3|torsdag|TORSDAG|Torsdag|
5|3|czwartek|CZWARTEK|Czwartek|
5|3|perşembe|PERŞEMBE|Perşembe|
5|3|星期四|
5|3|周四|
5|4|fri|FRI|Fri|
5|4|friday|FRIDAY|Friday|
5|4|freitag|FREITAG|Freitag|
5|4|vendredi|VENDREDI|Vendredi|
5|4|venerdì|VENERDÌ|Venerdì|
5|4|viernes|VIERNES|Viernes|
5|4|vrijdag|VRIJDAG|Vrijdag|
5|4|fredag|FREDAG|Fredag|
5|4|piątek|PIĄTEK|Piątek|
5|4|cuma|CUMA|Cuma|
5|4|星期五|
5|4|周五|
5|5|sat|SAT|Sat|
5|5|saturday|SATURDAY|Saturday|
5|5|samstag|SAMSTAG|Samstag|
5|5|samedi|SAMEDI|Samedi|
5|5|sabato|SABATO|Sabato|
5|5|sábado|SÁBADO|Sábado|
5|5|zaterdag|ZATERDAG|Zaterdag|
5|5|lördag|LÖRDAG|Lördag|
5|5|sobota|SOBOTA|Sobota|
5|5|cumartesi|CUMARTESI|Cumartesi|
5|5|星期六|
5|5|周六|
5|6|sun|SUN|Sun|
5|6|sunday|SUNDAY|Sunday|
5|6|sonntag|SONNTAG|Sonntag|
5|6|dimanche|DIMANCHE|Dimanche|
5|6|domenica|DOMENICA|Domenica|
5|6|domingo|DOMINGO|Domingo|
5|6|zondag|ZONDAG|Zondag|
5|6|söndag|SÖNDAG|Söndag|
5|6|niedziela|NIEDZIELA|Niedziela|
5|6|pazar|PAZAR|Pazar|
5|6|星期日|
5|6|周日|
6|0|h|H|
6|0|hour|HOUR|Hour|
6|0|stunde|STUNDE|Stunde|
6|0|heure|HEURE|Heure|
6|0|ora|ORA|Ora|
6|0|hora|HORA|Hora|
6|0|uur|UUR|Uur|
6|0|timme|TIMME|Timme|
6|0|godzina|GODZINA|Godzina|
6|0|saat|SAAT|Saat|
6|0|时|
6|0|hr|HR|Hr|
6|0|hours|HOURS|Hours|
6|0|stunden|STUNDEN|Stunden|
6|0|heures|HEURES|Heures|
6|0|ore|ORE|Ore|
6|0|horas|HORAS|Horas|
6|0|uren|UREN|Uren|
6|0|timmar|TIMMAR|Timmar|
6|0|godziny|GODZINY|Godziny|
6|0|saatler|SAATLER|Saatler|
6|0|小时|
6|1|m|M|
6|1|minute|MINUTE|Minute|
6|1|minuto|MINUTO|Minuto|
6|1|minuut|MINUUT|Minuut|
6|1|minut|MINUT|Minut|
6|1|minuta|MINUTA|Minuta|
6|1|dakika|DAKIKA|Dakika|
6|1|分|
6|1|min|MIN|Min|
6|1|minutes|MINUTES|Minutes|
6|1|minuten|MINUTEN|Minuten|
6|1|minuti|MINUTI|Minuti|
6|1|minutos|MINUTOS|Minutos|
6|1|minuter|MINUTER|Minuter|
6|1|minuty|MINUTY|Minuty|
6|1|dakikalar|DAKIKALAR|Dakikalar|
6|1|分钟|
6|2|s|S|
6|2|second|SECOND|Second|
6|2|sekunde|SEKUNDE|Sekunde|
6|2|seconde|SECONDE|Seconde|
6|2|secondo|SECONDO|Secondo|
6|2|segundo|SEGUNDO|Segundo|
6|2|sekund|SEKUND|Sekund|
6|2|sekunda|SEKUNDA|Sekunda|
6|2|saniye|SANIYE|Saniye|
6|2|秒|
6|2|sec|SEC|Sec|
6|2|seconds|SECONDS|Seconds|
6|2|sekunden|SEKUNDEN|Sekunden|
6|2|secondes|SECONDES|Secondes|
6|2|secondi|SECONDI|Secondi|
6|2|segundos|SEGUNDOS|Segundos|
6|2|seconden|SECONDEN|Seconden|
6|2|sekunder|SEKUNDER|Sekunder|
6|2|sekundy|SEKUNDY|Sekundy|
6|2|saniyeler|SANIYELER|Saniyeler|
6|0|godzin|GODZIN|Godzin|
7|0|a|A|
7|0|am|AM|Am|
7|0|morning|MORNING|Morning|
7|0|morgen|MORGEN|Morgen|
7|0|mattina|MATTINA|Mattina|
7|0|mañana|MAÑANA|Mañana|
7|0|manhã|MANHÃ|Manhã|
7|0|ochtend|OCHTEND|Ochtend|
7|0|morgon|MORGON|Morgon|
7|0|rano|RANO|Rano|
7|0|sabah|SABAH|Sabah|
7|0|上午|
7|1|p|P|
7|1|pm|PM|Pm|
7|1|afternoon|AFTERNOON|Afternoon|
7|1|nachmittag|NACHMITTAG|Nachmittag|
7|1|pomeriggio|POMERIGGIO|Pomeriggio|
7|1|tarde|TARDE|Tarde|
7|1|middag|MIDDAG|Middag|
7|1|eftermiddag|EFTERMIDDAG|Eftermiddag|
7|1|popołudnie|POPOŁUDNIE|Popołudnie|
7|1|öğleden|ÖĞLEDEN|Öğleden|
7|1|下午|
"#;
    let mut expected: [Namespace; 8] = std::array::from_fn(|_| Namespace::default());
    assert_eq!(WORDS.len(), 310);
    assert_eq!(snapshot.lines().count(), WORDS.len());
    let mut count = 0;
    for (line, &(id, value, base, variants)) in snapshot.lines().zip(WORDS) {
        let mut parts = line.split_terminator('|');
        let slot = parts.next().unwrap().parse::<usize>().unwrap();
        let number = parts.next().unwrap().parse::<i32>().unwrap();
        let key = parts.next().unwrap();
        assert_eq!((slot, number, key), (id as usize, value, base));
        assert!(parts.clone().eq(variants.iter().copied()));
        expected[slot].put_base(key.chars().map(u32::from).collect(), number);
        count += 1;
        for token in std::iter::once(key).chain(parts) {
            expected[slot].put_ext(token.chars().map(u32::from).collect(), number);
            if matches!(id, NamespaceId::Month | NamespaceId::Weekday) {
                assert_eq!(
                    default_calendar_name(token, id == NamespaceId::Weekday),
                    number
                );
            }
            count += 1;
        }
    }
    assert_eq!(count, 1146);
    for (actual, frozen) in defaults().iter().zip(expected) {
        assert_eq!(actual.base, frozen.base);
        assert_eq!(actual.base_order, frozen.base_order);
        assert_eq!(actual.ext, frozen.ext);
    }
}
/// Prepare a boundary name once, keeping month-before-weekday precedence.
pub fn boundary_names(token: &str) -> (i32, i32) {
    let month = default_calendar_name(token, false);
    (
        month,
        if month >= 1 {
            -1
        } else {
            default_calendar_name(token, true)
        },
    )
}

#[cfg(test)]
mod calendar_name_tests {
    use super::*;

    fn points(value: &str) -> Vec<u32> {
        value.chars().map(u32::from).collect()
    }

    #[test]
    fn restored_formatted_names_preserve_longest_prefix_and_case() {
        let mut data = NativeRules::library().data();
        data.tables[4] = Some(vec![
            (points("may"), 5),
            (points("harvester"), 4),
            (points("har"), 2),
            (points("harvest"), 3),
            (points(&"a".repeat(128)), 10),
        ]);
        let rules = NativeRules::from_data(data).unwrap();
        assert_eq!(
            rules.word(Rule::Month, &points("harvester 2024")),
            Some((4, 9))
        );
        assert_eq!(
            rules.word(Rule::Month, &points("harvest 2024")),
            Some((3, 7))
        );
        assert_eq!(rules.word(Rule::Month, &points("har 2024")), Some((2, 3)));
        assert_eq!(rules.word(Rule::Month, &points("May 2024")), None);
        assert_eq!(
            rules.word(Rule::Month, &points(&format!("{} 2024", "a".repeat(128)))),
            Some((10, 128))
        );
    }

    #[test]
    fn restored_empty_names_and_default_names_keep_distinct_roles() {
        let mut data = NativeRules::library().data();
        data.tables[4] = Some(Vec::new());
        let empty = NativeRules::from_data(data.clone()).unwrap();
        assert_eq!(empty.word(Rule::Month, &points("May 2024")), None);
        data.tables[4] = None;
        let default = NativeRules::from_data(data).unwrap();
        assert_eq!(default.word(Rule::Month, &points("May 2024")), Some((5, 3)));
    }

    #[test]
    fn utf8_names_preserve_every_original_unicode_rule() {
        for (rule, weekday) in [(Rule::Month, false), (Rule::Weekday, true)] {
            for (word, &expected) in &defaults()[rule_namespace(rule)].ext {
                let text: String = word
                    .iter()
                    .map(|&unit| char::from_u32(unit).unwrap())
                    .collect();
                assert_eq!(default_calendar_name(&text, weekday), expected);
                assert_eq!(default_lookup(rule, word), expected);
            }
            for unknown in ["", "certainly_not_a_stored_calendar_name", "mAy"] {
                assert_eq!(default_calendar_name(unknown, weekday), -1);
            }
        }
        assert_eq!(default_calendar_name("May", false), 5);
        assert_eq!(default_calendar_name("五月", false), 5);
        assert_eq!(default_calendar_name("haziran", false), 6);
        assert_eq!(default_calendar_name("Monday", true), 0);
    }

    #[test]
    fn detached_configuration_cannot_change_cached_library_names() {
        assert_eq!(default_calendar_name("May", false), 5);
        let mut custom = defaults()[rule_namespace(Rule::Month)].clone();
        custom.put_ext("May".chars().map(u32::from).collect(), 6);
        assert_eq!(
            custom
                .ext
                .get(&"May".chars().map(u32::from).collect::<Vec<_>>()),
            Some(&6)
        );
        assert_eq!(default_calendar_name("May", false), 5);
        assert_eq!(
            default_lookup(
                Rule::Month,
                &"May".chars().map(u32::from).collect::<Vec<_>>()
            ),
            5
        );
    }
}

#[cfg(test)]
mod index_tests {
    use super::*;
    use crate::parser::{core::Recognition, fields::Lenient, native};

    #[test]
    fn unique_and_detached_edits_both_retire_derived_data() {
        let mut owner = Namespace::default();
        let key = vec![97];
        owner.put_ext(key.clone(), 1);
        let address = Arc::as_ptr(&owner.0);
        assert_eq!(owner.fast().exact.get(&key), Some(1));
        owner.put_ext(key.clone(), 2);
        assert_eq!(Arc::as_ptr(&owner.0), address);
        assert_eq!(owner.fast().exact.get(&key), Some(2));
        owner.ext.insert(key.clone(), 3);
        assert_eq!(owner.fast().exact.get(&key), Some(3));
        owner.clear_recognition();
        assert_eq!(owner.fast().exact.get(&key), None);
        let frozen = owner.clone();
        owner.put_ext(key.clone(), 4);
        assert!(!owner.shares_rules(&frozen));
        assert_eq!(frozen.fast().exact.get(&key), None);
        assert_eq!(owner.fast().exact.get(&key), Some(4));
    }

    #[test]
    fn snapshot_keeps_detached_tables_and_unavailable_keys() {
        let mut owners = RuleOwners::default();
        let mut detached = owners[4].clone();
        detached.put_ext(vec![77, 97, 121], 5);
        owners.replace(4, detached);
        assert!(owners.0.is_some());
        let mut data = NativeRules::from_owners(owners, HashMap::new(), (false, true)).data();
        assert!(data.tables[4].is_some());
        for i in 0..8 {
            data.tables[i] = Some(Vec::new());
            assert_eq!(
                NativeRules::from_data(data.clone()).unwrap().data().tables,
                data.tables
            );
        }
        for key in [
            "Single",
            "é",
            "\u{7f}end",
            "\u{80}start",
            &"語".repeat(70000),
        ] {
            data.regions.push((
                key.chars().map(u32::from).collect(),
                NativeRegion {
                    key: key.to_owned(),
                    available: false,
                    fixed_offset_us: None,
                },
            ));
        }
        let rules = NativeRules::from_data(data.clone()).unwrap();
        for (key, zone) in data.regions {
            assert!(rules.may_match_region(&key));
            assert_eq!(Recognition::region(&rules, &key).unwrap().key, zone.key);
        }
        assert!(!rules.may_match_region(&[]));
        assert!(!rules.may_match_region(&[65]));
        assert!(!rules.may_match_region(&vec![83; 70001]));
    }

    #[test]
    fn every_owner_participates_in_binding_identity() {
        let mut owners = RuleOwners::default();
        for (i, rule) in [
            Rule::Jump,
            Rule::Pertain,
            Rule::Utc,
            Rule::Tz,
            Rule::Month,
            Rule::Weekday,
            Rule::Hms,
            Rule::Ampm,
        ]
        .into_iter()
        .enumerate()
        {
            let key = vec![0x10000 + i as u32];
            assert_eq!(owners.classify(&key).unwrap().value(rule), missing(rule));
            let old = owners[i].clone();
            let mut edited = old.clone();
            edited.put_ext(key.clone(), 1);
            owners.replace(i, edited);
            assert!(owners.classify(&key).unwrap().route() == Some(rule));
            assert_eq!(owners.classify(&key).unwrap().value(rule), 1);
            owners.replace(i, old);
            assert!(owners.0.is_none());
            assert_eq!(owners.classify(&key).unwrap().value(rule), missing(rule));
        }
    }

    #[test]
    fn edited_tables_mask_default_hits_without_building_prefix_indexes() {
        let mut owners = defaults().clone();

        let may: Token = "May".chars().map(u32::from).collect();
        owners[4].clear_recognition();
        owners[5].put_ext(may.clone(), 2);
        owners[0].put_ext(may.clone(), 0);
        let mut owners = RuleOwners::from(owners);
        let hit = owners.classify(&may).unwrap();
        assert_eq!(hit.value(Rule::Month), -1);
        assert_eq!(hit.value(Rule::Weekday), 2);
        assert!(hit.route() == Some(Rule::Weekday));
        assert_eq!(hit.value(Rule::Jump), 0);
        assert_eq!(namespace_value(&owners[5], Rule::Weekday, &may), 2);
        assert!(owners[5].index.0.get().is_none());
        owners.replace(4, defaults()[4].clone());
        assert!(owners.classify(&may).is_none());
        assert_eq!(longest_word(&owners, Rule::Weekday, &may), Some((2, 3)));
        assert!(owners[5].index.0.get().is_some());
    }

    #[test]
    fn borrowed_rules_preserve_jump_zero_and_ambiguous_month_priority() {
        let mut data = NativeRules::library().data();
        let key = vec![120];
        data.tables[0] = Some(vec![(key.clone(), 0)]);
        data.tables[4] = Some(vec![(key.clone(), 10)]);
        let simple = NativeRules::from_data(data.clone()).unwrap();
        assert_eq!(simple.classify(&key).unwrap().value(Rule::Jump), 0);
        data.tables[5] = Some(vec![(key.clone(), 1)]);
        let rules = NativeRules::from_data(data).unwrap();
        let mut borrowed = &rules;
        assert!(borrowed.classify(&key).is_none());
        assert_eq!(borrowed.query(Rule::Jump, &key).unwrap(), 0);
        assert_eq!(Recognition::flags(&borrowed), (true, false));
        assert_eq!(
            FormattedRules::word(&borrowed, Rule::Month, &key),
            Some((10, 1))
        );
        let parsed = native::parse_inner::<Lenient, _>(
            "14 x 2024",
            &mut native::Scratch::default(),
            &mut borrowed,
            native::Options {
                default: None,
                yearfirst: None,
                dayfirst: None,
                isoformat: false,
            },
        )
        .unwrap();
        assert_eq!(parsed.completed, [2024, 10, 14, 0, 0, 0, 0]);
    }
}
