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
#[derive(Default)]
struct LazyIndex(OnceLock<FastNamespace>);

impl Clone for LazyIndex {
    fn clone(&self) -> Self {
        Self::default()
    }
}

// Linear probing at no more than half load. Equality always compares the
// complete key, including surrogate code points from Python strings.
struct Table<V> {
    slots: Vec<Option<Entry<V>>>,
}
struct Entry<V> {
    key: Box<[u32]>,
    value: V,
}

impl<V: Copy> Table<V> {
    fn new(count: usize) -> Self {
        let size = (2 * count).next_power_of_two();
        Self {
            slots: std::iter::repeat_with(|| None).take(size).collect(),
        }
    }

    fn position(&self, key: &[u32]) -> usize {
        let hash = key
            .iter()
            .fold(0x811c9dc5u32, |h, &ch| (h ^ ch).wrapping_mul(0x01000193));
        let mask = self.slots.len() - 1;
        let mut i = (hash ^ (hash >> 16)) as usize & mask;
        while let Some(entry) = &self.slots[i] {
            if &*entry.key == key {
                break;
            }
            i = (i + 1) & mask;
        }
        i
    }

    fn insert(&mut self, key: &[u32], value: V) -> &mut V {
        let i = self.position(key);
        &mut self.slots[i]
            .get_or_insert_with(|| Entry {
                key: key.into(),
                value,
            })
            .value
    }

    fn get(&self, key: &[u32]) -> Option<V> {
        self.slots[self.position(key)]
            .as_ref()
            .map(|entry| entry.value)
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
    namespace: Option<usize>,
    value: i32,
    overlapped: bool,
}

impl Classification {
    pub(super) fn value(self, rule: Rule) -> i32 {
        if rule == Rule::Jump {
            return i32::from(self.jump);
        }
        let hit = self.namespace == Some(rule_namespace(rule));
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
                if i == 0 {
                    hit.jump = value != 0;
                } else if hit.namespace.is_some() {
                    hit.overlapped = true;
                } else {
                    hit.namespace = Some(i);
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
pub fn default_classify(token: &[u32]) -> Option<Classification> {
    static DEFAULT: OnceLock<VocabIndex> = OnceLock::new();
    DEFAULT
        .get_or_init(|| VocabIndex::build(defaults()))
        .classify(token)
}

fn same_owners(left: &[Owner; 8], right: &[Owner; 8]) -> bool {
    left.iter().zip(right).all(|(a, b)| a.shares_rules(b))
}

// Retain the identity of every namespace, but never copy its entries. A short
// edit/parse/delete cycle should pay only for lookup in the edited tables.
struct Overlay {
    owners: [Owner; 8],
    changed: u8,
}

impl Overlay {
    fn new(owners: &[Owner; 8]) -> Box<Self> {
        let mut changed = 0;
        for (i, (owner, default)) in owners.iter().zip(defaults()).enumerate() {
            if !owner.shares_rules(default) {
                changed |= 1 << i;
            }
        }
        Box::new(Self {
            owners: owners.clone(),
            changed,
        })
    }

    fn classify(&self, token: &[u32]) -> Option<Classification> {
        let mut hit = default_classify(token)?;
        if hit.namespace.is_some_and(|i| self.changed & (1 << i) != 0) {
            hit.namespace = None;
        }
        let mut changed = self.changed;
        while changed != 0 {
            let i = changed.trailing_zeros() as usize;
            changed &= changed - 1;
            let value = self.owners[i].ext.get(token);
            if i == 0 {
                hit.jump = value.is_some_and(|&v| v != 0);
            } else if let Some(&value) = value {
                // Conflicting plugin entries retain the original ordered queries.
                if hit.namespace.is_some() {
                    return None;
                }
                hit.namespace = Some(i);
                hit.value = value;
            }
        }
        Some(hit)
    }
}

/// Lazy bindings for non-library vocabularies. Readers borrow the static
/// fused table and consult only namespaces that differ from the library.
#[derive(Default)]
pub struct VocabCache(OnceLock<Box<Overlay>>);
impl VocabCache {
    /// Invalidate only if one or more of the eight bindings changed.
    pub fn retain_matching(&mut self, owners: &[Owner; 8]) {
        if self
            .0
            .get()
            .is_some_and(|old| !same_owners(&old.owners, owners))
        {
            self.0.take();
        }
    }

    /// Resolve a token against a borrowed snapshot, guarding all owner identities.
    pub fn classify(&self, owners: &[Owner; 8], token: &[u32]) -> Option<Classification> {
        if same_owners(owners, defaults()) {
            return default_classify(token);
        }
        let overlay = self.0.get_or_init(|| Overlay::new(owners));
        if !same_owners(&overlay.owners, owners) {
            return None;
        }
        overlay.classify(token)
    }
}

/// Region recognition metadata permitted in detached native workers.
#[derive(Clone, Debug, serde::Serialize, serde::Deserialize)]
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
    owners: [Owner; 8],
    vocab: VocabCache,
    prefix: OnceLock<PrefixIndex>,
    regions: HashMap<Token, Arc<NativeRegion>>,
}

/// Official plugin kwargs contain values, never interpreter addresses or Python
/// objects. This representation is rebuilt once per invocation, never per row.
#[derive(Clone, serde::Serialize, serde::Deserialize)]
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
        let snapshot = if regions.is_empty() && same_owners(&owners, defaults()) {
            None
        } else {
            Some(Arc::new(Snapshot {
                owners,
                regions,
                vocab: VocabCache::default(),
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

    fn classify_token(&self, token: &[u32]) -> Option<Classification> {
        match &self.snapshot {
            Some(snapshot) => snapshot.vocab.classify(&snapshot.owners, token),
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
        let mut owners = defaults().clone();
        for (i, table) in data.tables.into_iter().enumerate() {
            let Some(table) = table else {
                continue;
            };
            owners[i] = Namespace::default();
            let bounds = match i {
                3 => (-86399, 86399),
                4 => (1, 12),
                5 => (0, 6),
                6 => (0, 2),
                7 => (0, 1),
                _ => (0, 1),
            };
            for (key, value) in table {
                if key.is_empty()
                    || key.iter().any(|&c| c > 0x10ffff)
                    || !(bounds.0..=bounds.1).contains(&value)
                    || owners[i].ext.insert(key, value).is_some()
                {
                    return Err(super::fields::ParseError::Value(
                        "invalid native parser vocabulary snapshot".into(),
                    ));
                }
            }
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
        Ok(Self::snapshot(owners, regions, data.flags))
    }
}

impl RuleLookup for NativeRules {
    fn classify(&mut self, token: &[u32]) -> Option<Classification> {
        self.classify_token(token)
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

/// Find the longest matching region prefix in the prepared registry.
pub fn longest_region<T>(
    regions: &HashMap<Token, Arc<T>>,
    input: &[u32],
) -> Option<(Arc<T>, usize)> {
    regions
        .iter()
        .filter(|(key, _)| input.starts_with(key.as_slice()))
        .max_by_key(|(key, _)| key.len())
        .map(|(key, value)| (value.clone(), key.len()))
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
    match rule {
        Rule::Jump => 0,
        Rule::Pertain => 1,
        Rule::Utc => 2,
        Rule::Tz => 3,
        Rule::Month => 4,
        Rule::Weekday => 5,
        Rule::Hms | Rule::HmsContains => 6,
        Rule::Ampm => 7,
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
    fn classify(&mut self, token: &[u32]) -> Option<Classification> {
        self.classify_token(token)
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
    static NAMES: std::sync::OnceLock<[HashMap<String, i32>; 2]> = std::sync::OnceLock::new();
    let names = NAMES.get_or_init(|| {
        std::array::from_fn(|index| {
            let rule = if index == 0 {
                Rule::Month
            } else {
                Rule::Weekday
            };
            defaults()[rule_namespace(rule)]
                .ext
                .iter()
                .map(|(word, &value)| {
                    // Defaults are created exclusively from Rust string chars;
                    // their u32 values are therefore Unicode scalars by construction.
                    #[expect(clippy::expect_used, reason = "Only Rust chars populate the default vocabulary, so every unit is a Unicode scalar")]
                    let text = word
                        .iter()
                        .map(|&unit| {
                            char::from_u32(unit)
                                .expect("library default word contains Unicode scalars")
                        })
                        .collect::<String>();
                    (text, value)
                })
                .collect()
        })
    });
    names[usize::from(weekday)]
        .get(token)
        .copied()
        .unwrap_or(-1)
}

/// Borrow the immutable default vocabulary.
pub fn defaults() -> &'static [Namespace; 8] {
    static DEFAULTS: std::sync::OnceLock<[Namespace; 8]> = std::sync::OnceLock::new();
    DEFAULTS.get_or_init(|| {
        let mut all: [Namespace; 8] = std::array::from_fn(|_| Namespace::default());
        all[0].put_base("t".chars().map(u32::from).collect(), 1);
        all[0].put_ext("t".chars().map(u32::from).collect(), 1);
        all[0].put_ext("T".chars().map(u32::from).collect(), 1);
        all[0].put_base("rd".chars().map(u32::from).collect(), 1);
        all[0].put_ext("rd".chars().map(u32::from).collect(), 1);
        all[0].put_ext("RD".chars().map(u32::from).collect(), 1);
        all[0].put_ext("Rd".chars().map(u32::from).collect(), 1);
        all[0].put_base("of".chars().map(u32::from).collect(), 1);
        all[0].put_ext("of".chars().map(u32::from).collect(), 1);
        all[0].put_ext("OF".chars().map(u32::from).collect(), 1);
        all[0].put_ext("Of".chars().map(u32::from).collect(), 1);
        all[0].put_base("on".chars().map(u32::from).collect(), 1);
        all[0].put_ext("on".chars().map(u32::from).collect(), 1);
        all[0].put_ext("ON".chars().map(u32::from).collect(), 1);
        all[0].put_ext("On".chars().map(u32::from).collect(), 1);
        all[0].put_base(";".chars().map(u32::from).collect(), 1);
        all[0].put_ext(";".chars().map(u32::from).collect(), 1);
        all[0].put_base("ad".chars().map(u32::from).collect(), 1);
        all[0].put_ext("ad".chars().map(u32::from).collect(), 1);
        all[0].put_ext("AD".chars().map(u32::from).collect(), 1);
        all[0].put_ext("Ad".chars().map(u32::from).collect(), 1);
        all[0].put_base(",".chars().map(u32::from).collect(), 1);
        all[0].put_ext(",".chars().map(u32::from).collect(), 1);
        all[0].put_base("m".chars().map(u32::from).collect(), 1);
        all[0].put_ext("m".chars().map(u32::from).collect(), 1);
        all[0].put_ext("M".chars().map(u32::from).collect(), 1);
        all[0].put_base("日".chars().map(u32::from).collect(), 1);
        all[0].put_ext("日".chars().map(u32::from).collect(), 1);
        all[0].put_base("/".chars().map(u32::from).collect(), 1);
        all[0].put_ext("/".chars().map(u32::from).collect(), 1);
        all[0].put_base("nd".chars().map(u32::from).collect(), 1);
        all[0].put_ext("nd".chars().map(u32::from).collect(), 1);
        all[0].put_ext("ND".chars().map(u32::from).collect(), 1);
        all[0].put_ext("Nd".chars().map(u32::from).collect(), 1);
        all[0].put_base("月".chars().map(u32::from).collect(), 1);
        all[0].put_ext("月".chars().map(u32::from).collect(), 1);
        all[0].put_base("at".chars().map(u32::from).collect(), 1);
        all[0].put_ext("at".chars().map(u32::from).collect(), 1);
        all[0].put_ext("AT".chars().map(u32::from).collect(), 1);
        all[0].put_ext("At".chars().map(u32::from).collect(), 1);
        all[0].put_base("年".chars().map(u32::from).collect(), 1);
        all[0].put_ext("年".chars().map(u32::from).collect(), 1);
        all[0].put_base("-".chars().map(u32::from).collect(), 1);
        all[0].put_ext("-".chars().map(u32::from).collect(), 1);
        all[0].put_base("'".chars().map(u32::from).collect(), 1);
        all[0].put_ext("'".chars().map(u32::from).collect(), 1);
        all[0].put_base("and".chars().map(u32::from).collect(), 1);
        all[0].put_ext("and".chars().map(u32::from).collect(), 1);
        all[0].put_ext("AND".chars().map(u32::from).collect(), 1);
        all[0].put_ext("And".chars().map(u32::from).collect(), 1);
        all[0].put_base(" ".chars().map(u32::from).collect(), 1);
        all[0].put_ext(" ".chars().map(u32::from).collect(), 1);
        all[0].put_base("th".chars().map(u32::from).collect(), 1);
        all[0].put_ext("th".chars().map(u32::from).collect(), 1);
        all[0].put_ext("TH".chars().map(u32::from).collect(), 1);
        all[0].put_ext("Th".chars().map(u32::from).collect(), 1);
        all[0].put_base(".".chars().map(u32::from).collect(), 1);
        all[0].put_ext(".".chars().map(u32::from).collect(), 1);
        all[0].put_base("st".chars().map(u32::from).collect(), 1);
        all[0].put_ext("st".chars().map(u32::from).collect(), 1);
        all[0].put_ext("ST".chars().map(u32::from).collect(), 1);
        all[0].put_ext("St".chars().map(u32::from).collect(), 1);
        all[1].put_base("of".chars().map(u32::from).collect(), 1);
        all[1].put_ext("of".chars().map(u32::from).collect(), 1);
        all[1].put_ext("OF".chars().map(u32::from).collect(), 1);
        all[1].put_ext("Of".chars().map(u32::from).collect(), 1);
        all[2].put_base("gmt".chars().map(u32::from).collect(), 1);
        all[2].put_ext("gmt".chars().map(u32::from).collect(), 1);
        all[2].put_ext("GMT".chars().map(u32::from).collect(), 1);
        all[2].put_ext("Gmt".chars().map(u32::from).collect(), 1);
        all[2].put_base("z".chars().map(u32::from).collect(), 1);
        all[2].put_ext("z".chars().map(u32::from).collect(), 1);
        all[2].put_ext("Z".chars().map(u32::from).collect(), 1);
        all[2].put_base("utc".chars().map(u32::from).collect(), 1);
        all[2].put_ext("utc".chars().map(u32::from).collect(), 1);
        all[2].put_ext("UTC".chars().map(u32::from).collect(), 1);
        all[2].put_ext("Utc".chars().map(u32::from).collect(), 1);
        all[4].put_base("jan".chars().map(u32::from).collect(), 1);
        all[4].put_ext("jan".chars().map(u32::from).collect(), 1);
        all[4].put_ext("JAN".chars().map(u32::from).collect(), 1);
        all[4].put_ext("Jan".chars().map(u32::from).collect(), 1);
        all[4].put_base("january".chars().map(u32::from).collect(), 1);
        all[4].put_ext("january".chars().map(u32::from).collect(), 1);
        all[4].put_ext("JANUARY".chars().map(u32::from).collect(), 1);
        all[4].put_ext("January".chars().map(u32::from).collect(), 1);
        all[4].put_base("januar".chars().map(u32::from).collect(), 1);
        all[4].put_ext("januar".chars().map(u32::from).collect(), 1);
        all[4].put_ext("JANUAR".chars().map(u32::from).collect(), 1);
        all[4].put_ext("Januar".chars().map(u32::from).collect(), 1);
        all[4].put_base("janvier".chars().map(u32::from).collect(), 1);
        all[4].put_ext("janvier".chars().map(u32::from).collect(), 1);
        all[4].put_ext("JANVIER".chars().map(u32::from).collect(), 1);
        all[4].put_ext("Janvier".chars().map(u32::from).collect(), 1);
        all[4].put_base("gennaio".chars().map(u32::from).collect(), 1);
        all[4].put_ext("gennaio".chars().map(u32::from).collect(), 1);
        all[4].put_ext("GENNAIO".chars().map(u32::from).collect(), 1);
        all[4].put_ext("Gennaio".chars().map(u32::from).collect(), 1);
        all[4].put_base("enero".chars().map(u32::from).collect(), 1);
        all[4].put_ext("enero".chars().map(u32::from).collect(), 1);
        all[4].put_ext("ENERO".chars().map(u32::from).collect(), 1);
        all[4].put_ext("Enero".chars().map(u32::from).collect(), 1);
        all[4].put_base("janeiro".chars().map(u32::from).collect(), 1);
        all[4].put_ext("janeiro".chars().map(u32::from).collect(), 1);
        all[4].put_ext("JANEIRO".chars().map(u32::from).collect(), 1);
        all[4].put_ext("Janeiro".chars().map(u32::from).collect(), 1);
        all[4].put_base("januari".chars().map(u32::from).collect(), 1);
        all[4].put_ext("januari".chars().map(u32::from).collect(), 1);
        all[4].put_ext("JANUARI".chars().map(u32::from).collect(), 1);
        all[4].put_ext("Januari".chars().map(u32::from).collect(), 1);
        all[4].put_base("stycznia".chars().map(u32::from).collect(), 1);
        all[4].put_ext("stycznia".chars().map(u32::from).collect(), 1);
        all[4].put_ext("STYCZNIA".chars().map(u32::from).collect(), 1);
        all[4].put_ext("Stycznia".chars().map(u32::from).collect(), 1);
        all[4].put_base("ocak".chars().map(u32::from).collect(), 1);
        all[4].put_ext("ocak".chars().map(u32::from).collect(), 1);
        all[4].put_ext("OCAK".chars().map(u32::from).collect(), 1);
        all[4].put_ext("Ocak".chars().map(u32::from).collect(), 1);
        all[4].put_base("一月".chars().map(u32::from).collect(), 1);
        all[4].put_ext("一月".chars().map(u32::from).collect(), 1);
        all[4].put_base("feb".chars().map(u32::from).collect(), 2);
        all[4].put_ext("feb".chars().map(u32::from).collect(), 2);
        all[4].put_ext("FEB".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Feb".chars().map(u32::from).collect(), 2);
        all[4].put_base("february".chars().map(u32::from).collect(), 2);
        all[4].put_ext("february".chars().map(u32::from).collect(), 2);
        all[4].put_ext("FEBRUARY".chars().map(u32::from).collect(), 2);
        all[4].put_ext("February".chars().map(u32::from).collect(), 2);
        all[4].put_base("februar".chars().map(u32::from).collect(), 2);
        all[4].put_ext("februar".chars().map(u32::from).collect(), 2);
        all[4].put_ext("FEBRUAR".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Februar".chars().map(u32::from).collect(), 2);
        all[4].put_base("février".chars().map(u32::from).collect(), 2);
        all[4].put_ext("février".chars().map(u32::from).collect(), 2);
        all[4].put_ext("FÉVRIER".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Février".chars().map(u32::from).collect(), 2);
        all[4].put_base("febbraio".chars().map(u32::from).collect(), 2);
        all[4].put_ext("febbraio".chars().map(u32::from).collect(), 2);
        all[4].put_ext("FEBBRAIO".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Febbraio".chars().map(u32::from).collect(), 2);
        all[4].put_base("febrero".chars().map(u32::from).collect(), 2);
        all[4].put_ext("febrero".chars().map(u32::from).collect(), 2);
        all[4].put_ext("FEBRERO".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Febrero".chars().map(u32::from).collect(), 2);
        all[4].put_base("fevereiro".chars().map(u32::from).collect(), 2);
        all[4].put_ext("fevereiro".chars().map(u32::from).collect(), 2);
        all[4].put_ext("FEVEREIRO".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Fevereiro".chars().map(u32::from).collect(), 2);
        all[4].put_base("februari".chars().map(u32::from).collect(), 2);
        all[4].put_ext("februari".chars().map(u32::from).collect(), 2);
        all[4].put_ext("FEBRUARI".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Februari".chars().map(u32::from).collect(), 2);
        all[4].put_base("lutego".chars().map(u32::from).collect(), 2);
        all[4].put_ext("lutego".chars().map(u32::from).collect(), 2);
        all[4].put_ext("LUTEGO".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Lutego".chars().map(u32::from).collect(), 2);
        all[4].put_base("şubat".chars().map(u32::from).collect(), 2);
        all[4].put_ext("şubat".chars().map(u32::from).collect(), 2);
        all[4].put_ext("ŞUBAT".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Şubat".chars().map(u32::from).collect(), 2);
        all[4].put_base("二月".chars().map(u32::from).collect(), 2);
        all[4].put_ext("二月".chars().map(u32::from).collect(), 2);
        all[4].put_base("febr".chars().map(u32::from).collect(), 2);
        all[4].put_ext("febr".chars().map(u32::from).collect(), 2);
        all[4].put_ext("FEBR".chars().map(u32::from).collect(), 2);
        all[4].put_ext("Febr".chars().map(u32::from).collect(), 2);
        all[4].put_base("mar".chars().map(u32::from).collect(), 3);
        all[4].put_ext("mar".chars().map(u32::from).collect(), 3);
        all[4].put_ext("MAR".chars().map(u32::from).collect(), 3);
        all[4].put_ext("Mar".chars().map(u32::from).collect(), 3);
        all[4].put_base("march".chars().map(u32::from).collect(), 3);
        all[4].put_ext("march".chars().map(u32::from).collect(), 3);
        all[4].put_ext("MARCH".chars().map(u32::from).collect(), 3);
        all[4].put_ext("March".chars().map(u32::from).collect(), 3);
        all[4].put_base("märz".chars().map(u32::from).collect(), 3);
        all[4].put_ext("märz".chars().map(u32::from).collect(), 3);
        all[4].put_ext("MÄRZ".chars().map(u32::from).collect(), 3);
        all[4].put_ext("März".chars().map(u32::from).collect(), 3);
        all[4].put_base("mars".chars().map(u32::from).collect(), 3);
        all[4].put_ext("mars".chars().map(u32::from).collect(), 3);
        all[4].put_ext("MARS".chars().map(u32::from).collect(), 3);
        all[4].put_ext("Mars".chars().map(u32::from).collect(), 3);
        all[4].put_base("marzo".chars().map(u32::from).collect(), 3);
        all[4].put_ext("marzo".chars().map(u32::from).collect(), 3);
        all[4].put_ext("MARZO".chars().map(u32::from).collect(), 3);
        all[4].put_ext("Marzo".chars().map(u32::from).collect(), 3);
        all[4].put_base("março".chars().map(u32::from).collect(), 3);
        all[4].put_ext("março".chars().map(u32::from).collect(), 3);
        all[4].put_ext("MARÇO".chars().map(u32::from).collect(), 3);
        all[4].put_ext("Março".chars().map(u32::from).collect(), 3);
        all[4].put_base("maart".chars().map(u32::from).collect(), 3);
        all[4].put_ext("maart".chars().map(u32::from).collect(), 3);
        all[4].put_ext("MAART".chars().map(u32::from).collect(), 3);
        all[4].put_ext("Maart".chars().map(u32::from).collect(), 3);
        all[4].put_base("marca".chars().map(u32::from).collect(), 3);
        all[4].put_ext("marca".chars().map(u32::from).collect(), 3);
        all[4].put_ext("MARCA".chars().map(u32::from).collect(), 3);
        all[4].put_ext("Marca".chars().map(u32::from).collect(), 3);
        all[4].put_base("mart".chars().map(u32::from).collect(), 3);
        all[4].put_ext("mart".chars().map(u32::from).collect(), 3);
        all[4].put_ext("MART".chars().map(u32::from).collect(), 3);
        all[4].put_ext("Mart".chars().map(u32::from).collect(), 3);
        all[4].put_base("三月".chars().map(u32::from).collect(), 3);
        all[4].put_ext("三月".chars().map(u32::from).collect(), 3);
        all[4].put_base("apr".chars().map(u32::from).collect(), 4);
        all[4].put_ext("apr".chars().map(u32::from).collect(), 4);
        all[4].put_ext("APR".chars().map(u32::from).collect(), 4);
        all[4].put_ext("Apr".chars().map(u32::from).collect(), 4);
        all[4].put_base("april".chars().map(u32::from).collect(), 4);
        all[4].put_ext("april".chars().map(u32::from).collect(), 4);
        all[4].put_ext("APRIL".chars().map(u32::from).collect(), 4);
        all[4].put_ext("April".chars().map(u32::from).collect(), 4);
        all[4].put_base("avril".chars().map(u32::from).collect(), 4);
        all[4].put_ext("avril".chars().map(u32::from).collect(), 4);
        all[4].put_ext("AVRIL".chars().map(u32::from).collect(), 4);
        all[4].put_ext("Avril".chars().map(u32::from).collect(), 4);
        all[4].put_base("aprile".chars().map(u32::from).collect(), 4);
        all[4].put_ext("aprile".chars().map(u32::from).collect(), 4);
        all[4].put_ext("APRILE".chars().map(u32::from).collect(), 4);
        all[4].put_ext("Aprile".chars().map(u32::from).collect(), 4);
        all[4].put_base("abril".chars().map(u32::from).collect(), 4);
        all[4].put_ext("abril".chars().map(u32::from).collect(), 4);
        all[4].put_ext("ABRIL".chars().map(u32::from).collect(), 4);
        all[4].put_ext("Abril".chars().map(u32::from).collect(), 4);
        all[4].put_base("kwietnia".chars().map(u32::from).collect(), 4);
        all[4].put_ext("kwietnia".chars().map(u32::from).collect(), 4);
        all[4].put_ext("KWIETNIA".chars().map(u32::from).collect(), 4);
        all[4].put_ext("Kwietnia".chars().map(u32::from).collect(), 4);
        all[4].put_base("nisan".chars().map(u32::from).collect(), 4);
        all[4].put_ext("nisan".chars().map(u32::from).collect(), 4);
        all[4].put_ext("NISAN".chars().map(u32::from).collect(), 4);
        all[4].put_ext("Nisan".chars().map(u32::from).collect(), 4);
        all[4].put_base("四月".chars().map(u32::from).collect(), 4);
        all[4].put_ext("四月".chars().map(u32::from).collect(), 4);
        all[4].put_base("may".chars().map(u32::from).collect(), 5);
        all[4].put_ext("may".chars().map(u32::from).collect(), 5);
        all[4].put_ext("MAY".chars().map(u32::from).collect(), 5);
        all[4].put_ext("May".chars().map(u32::from).collect(), 5);
        all[4].put_base("mai".chars().map(u32::from).collect(), 5);
        all[4].put_ext("mai".chars().map(u32::from).collect(), 5);
        all[4].put_ext("MAI".chars().map(u32::from).collect(), 5);
        all[4].put_ext("Mai".chars().map(u32::from).collect(), 5);
        all[4].put_base("maggio".chars().map(u32::from).collect(), 5);
        all[4].put_ext("maggio".chars().map(u32::from).collect(), 5);
        all[4].put_ext("MAGGIO".chars().map(u32::from).collect(), 5);
        all[4].put_ext("Maggio".chars().map(u32::from).collect(), 5);
        all[4].put_base("mayo".chars().map(u32::from).collect(), 5);
        all[4].put_ext("mayo".chars().map(u32::from).collect(), 5);
        all[4].put_ext("MAYO".chars().map(u32::from).collect(), 5);
        all[4].put_ext("Mayo".chars().map(u32::from).collect(), 5);
        all[4].put_base("maio".chars().map(u32::from).collect(), 5);
        all[4].put_ext("maio".chars().map(u32::from).collect(), 5);
        all[4].put_ext("MAIO".chars().map(u32::from).collect(), 5);
        all[4].put_ext("Maio".chars().map(u32::from).collect(), 5);
        all[4].put_base("mei".chars().map(u32::from).collect(), 5);
        all[4].put_ext("mei".chars().map(u32::from).collect(), 5);
        all[4].put_ext("MEI".chars().map(u32::from).collect(), 5);
        all[4].put_ext("Mei".chars().map(u32::from).collect(), 5);
        all[4].put_base("maj".chars().map(u32::from).collect(), 5);
        all[4].put_ext("maj".chars().map(u32::from).collect(), 5);
        all[4].put_ext("MAJ".chars().map(u32::from).collect(), 5);
        all[4].put_ext("Maj".chars().map(u32::from).collect(), 5);
        all[4].put_base("maja".chars().map(u32::from).collect(), 5);
        all[4].put_ext("maja".chars().map(u32::from).collect(), 5);
        all[4].put_ext("MAJA".chars().map(u32::from).collect(), 5);
        all[4].put_ext("Maja".chars().map(u32::from).collect(), 5);
        all[4].put_base("mayıs".chars().map(u32::from).collect(), 5);
        all[4].put_ext("mayıs".chars().map(u32::from).collect(), 5);
        all[4].put_ext("MAYIS".chars().map(u32::from).collect(), 5);
        all[4].put_ext("Mayıs".chars().map(u32::from).collect(), 5);
        all[4].put_base("五月".chars().map(u32::from).collect(), 5);
        all[4].put_ext("五月".chars().map(u32::from).collect(), 5);
        all[4].put_base("jun".chars().map(u32::from).collect(), 6);
        all[4].put_ext("jun".chars().map(u32::from).collect(), 6);
        all[4].put_ext("JUN".chars().map(u32::from).collect(), 6);
        all[4].put_ext("Jun".chars().map(u32::from).collect(), 6);
        all[4].put_base("june".chars().map(u32::from).collect(), 6);
        all[4].put_ext("june".chars().map(u32::from).collect(), 6);
        all[4].put_ext("JUNE".chars().map(u32::from).collect(), 6);
        all[4].put_ext("June".chars().map(u32::from).collect(), 6);
        all[4].put_base("juni".chars().map(u32::from).collect(), 6);
        all[4].put_ext("juni".chars().map(u32::from).collect(), 6);
        all[4].put_ext("JUNI".chars().map(u32::from).collect(), 6);
        all[4].put_ext("Juni".chars().map(u32::from).collect(), 6);
        all[4].put_base("juin".chars().map(u32::from).collect(), 6);
        all[4].put_ext("juin".chars().map(u32::from).collect(), 6);
        all[4].put_ext("JUIN".chars().map(u32::from).collect(), 6);
        all[4].put_ext("Juin".chars().map(u32::from).collect(), 6);
        all[4].put_base("giugno".chars().map(u32::from).collect(), 6);
        all[4].put_ext("giugno".chars().map(u32::from).collect(), 6);
        all[4].put_ext("GIUGNO".chars().map(u32::from).collect(), 6);
        all[4].put_ext("Giugno".chars().map(u32::from).collect(), 6);
        all[4].put_base("junio".chars().map(u32::from).collect(), 6);
        all[4].put_ext("junio".chars().map(u32::from).collect(), 6);
        all[4].put_ext("JUNIO".chars().map(u32::from).collect(), 6);
        all[4].put_ext("Junio".chars().map(u32::from).collect(), 6);
        all[4].put_base("junho".chars().map(u32::from).collect(), 6);
        all[4].put_ext("junho".chars().map(u32::from).collect(), 6);
        all[4].put_ext("JUNHO".chars().map(u32::from).collect(), 6);
        all[4].put_ext("Junho".chars().map(u32::from).collect(), 6);
        all[4].put_base("czerwca".chars().map(u32::from).collect(), 6);
        all[4].put_ext("czerwca".chars().map(u32::from).collect(), 6);
        all[4].put_ext("CZERWCA".chars().map(u32::from).collect(), 6);
        all[4].put_ext("Czerwca".chars().map(u32::from).collect(), 6);
        all[4].put_base("haziran".chars().map(u32::from).collect(), 6);
        all[4].put_ext("haziran".chars().map(u32::from).collect(), 6);
        all[4].put_ext("HAZIRAN".chars().map(u32::from).collect(), 6);
        all[4].put_ext("Haziran".chars().map(u32::from).collect(), 6);
        all[4].put_base("六月".chars().map(u32::from).collect(), 6);
        all[4].put_ext("六月".chars().map(u32::from).collect(), 6);
        all[4].put_base("jul".chars().map(u32::from).collect(), 7);
        all[4].put_ext("jul".chars().map(u32::from).collect(), 7);
        all[4].put_ext("JUL".chars().map(u32::from).collect(), 7);
        all[4].put_ext("Jul".chars().map(u32::from).collect(), 7);
        all[4].put_base("july".chars().map(u32::from).collect(), 7);
        all[4].put_ext("july".chars().map(u32::from).collect(), 7);
        all[4].put_ext("JULY".chars().map(u32::from).collect(), 7);
        all[4].put_ext("July".chars().map(u32::from).collect(), 7);
        all[4].put_base("juli".chars().map(u32::from).collect(), 7);
        all[4].put_ext("juli".chars().map(u32::from).collect(), 7);
        all[4].put_ext("JULI".chars().map(u32::from).collect(), 7);
        all[4].put_ext("Juli".chars().map(u32::from).collect(), 7);
        all[4].put_base("juillet".chars().map(u32::from).collect(), 7);
        all[4].put_ext("juillet".chars().map(u32::from).collect(), 7);
        all[4].put_ext("JUILLET".chars().map(u32::from).collect(), 7);
        all[4].put_ext("Juillet".chars().map(u32::from).collect(), 7);
        all[4].put_base("luglio".chars().map(u32::from).collect(), 7);
        all[4].put_ext("luglio".chars().map(u32::from).collect(), 7);
        all[4].put_ext("LUGLIO".chars().map(u32::from).collect(), 7);
        all[4].put_ext("Luglio".chars().map(u32::from).collect(), 7);
        all[4].put_base("julio".chars().map(u32::from).collect(), 7);
        all[4].put_ext("julio".chars().map(u32::from).collect(), 7);
        all[4].put_ext("JULIO".chars().map(u32::from).collect(), 7);
        all[4].put_ext("Julio".chars().map(u32::from).collect(), 7);
        all[4].put_base("julho".chars().map(u32::from).collect(), 7);
        all[4].put_ext("julho".chars().map(u32::from).collect(), 7);
        all[4].put_ext("JULHO".chars().map(u32::from).collect(), 7);
        all[4].put_ext("Julho".chars().map(u32::from).collect(), 7);
        all[4].put_base("lipca".chars().map(u32::from).collect(), 7);
        all[4].put_ext("lipca".chars().map(u32::from).collect(), 7);
        all[4].put_ext("LIPCA".chars().map(u32::from).collect(), 7);
        all[4].put_ext("Lipca".chars().map(u32::from).collect(), 7);
        all[4].put_base("temmuz".chars().map(u32::from).collect(), 7);
        all[4].put_ext("temmuz".chars().map(u32::from).collect(), 7);
        all[4].put_ext("TEMMUZ".chars().map(u32::from).collect(), 7);
        all[4].put_ext("Temmuz".chars().map(u32::from).collect(), 7);
        all[4].put_base("七月".chars().map(u32::from).collect(), 7);
        all[4].put_ext("七月".chars().map(u32::from).collect(), 7);
        all[4].put_base("aug".chars().map(u32::from).collect(), 8);
        all[4].put_ext("aug".chars().map(u32::from).collect(), 8);
        all[4].put_ext("AUG".chars().map(u32::from).collect(), 8);
        all[4].put_ext("Aug".chars().map(u32::from).collect(), 8);
        all[4].put_base("august".chars().map(u32::from).collect(), 8);
        all[4].put_ext("august".chars().map(u32::from).collect(), 8);
        all[4].put_ext("AUGUST".chars().map(u32::from).collect(), 8);
        all[4].put_ext("August".chars().map(u32::from).collect(), 8);
        all[4].put_base("août".chars().map(u32::from).collect(), 8);
        all[4].put_ext("août".chars().map(u32::from).collect(), 8);
        all[4].put_ext("AOÛT".chars().map(u32::from).collect(), 8);
        all[4].put_ext("Août".chars().map(u32::from).collect(), 8);
        all[4].put_base("agosto".chars().map(u32::from).collect(), 8);
        all[4].put_ext("agosto".chars().map(u32::from).collect(), 8);
        all[4].put_ext("AGOSTO".chars().map(u32::from).collect(), 8);
        all[4].put_ext("Agosto".chars().map(u32::from).collect(), 8);
        all[4].put_base("augustus".chars().map(u32::from).collect(), 8);
        all[4].put_ext("augustus".chars().map(u32::from).collect(), 8);
        all[4].put_ext("AUGUSTUS".chars().map(u32::from).collect(), 8);
        all[4].put_ext("Augustus".chars().map(u32::from).collect(), 8);
        all[4].put_base("augusti".chars().map(u32::from).collect(), 8);
        all[4].put_ext("augusti".chars().map(u32::from).collect(), 8);
        all[4].put_ext("AUGUSTI".chars().map(u32::from).collect(), 8);
        all[4].put_ext("Augusti".chars().map(u32::from).collect(), 8);
        all[4].put_base("sierpnia".chars().map(u32::from).collect(), 8);
        all[4].put_ext("sierpnia".chars().map(u32::from).collect(), 8);
        all[4].put_ext("SIERPNIA".chars().map(u32::from).collect(), 8);
        all[4].put_ext("Sierpnia".chars().map(u32::from).collect(), 8);
        all[4].put_base("ağustos".chars().map(u32::from).collect(), 8);
        all[4].put_ext("ağustos".chars().map(u32::from).collect(), 8);
        all[4].put_ext("AĞUSTOS".chars().map(u32::from).collect(), 8);
        all[4].put_ext("Ağustos".chars().map(u32::from).collect(), 8);
        all[4].put_base("八月".chars().map(u32::from).collect(), 8);
        all[4].put_ext("八月".chars().map(u32::from).collect(), 8);
        all[4].put_base("sep".chars().map(u32::from).collect(), 9);
        all[4].put_ext("sep".chars().map(u32::from).collect(), 9);
        all[4].put_ext("SEP".chars().map(u32::from).collect(), 9);
        all[4].put_ext("Sep".chars().map(u32::from).collect(), 9);
        all[4].put_base("september".chars().map(u32::from).collect(), 9);
        all[4].put_ext("september".chars().map(u32::from).collect(), 9);
        all[4].put_ext("SEPTEMBER".chars().map(u32::from).collect(), 9);
        all[4].put_ext("September".chars().map(u32::from).collect(), 9);
        all[4].put_base("septembre".chars().map(u32::from).collect(), 9);
        all[4].put_ext("septembre".chars().map(u32::from).collect(), 9);
        all[4].put_ext("SEPTEMBRE".chars().map(u32::from).collect(), 9);
        all[4].put_ext("Septembre".chars().map(u32::from).collect(), 9);
        all[4].put_base("settembre".chars().map(u32::from).collect(), 9);
        all[4].put_ext("settembre".chars().map(u32::from).collect(), 9);
        all[4].put_ext("SETTEMBRE".chars().map(u32::from).collect(), 9);
        all[4].put_ext("Settembre".chars().map(u32::from).collect(), 9);
        all[4].put_base("septiembre".chars().map(u32::from).collect(), 9);
        all[4].put_ext("septiembre".chars().map(u32::from).collect(), 9);
        all[4].put_ext("SEPTIEMBRE".chars().map(u32::from).collect(), 9);
        all[4].put_ext("Septiembre".chars().map(u32::from).collect(), 9);
        all[4].put_base("setembro".chars().map(u32::from).collect(), 9);
        all[4].put_ext("setembro".chars().map(u32::from).collect(), 9);
        all[4].put_ext("SETEMBRO".chars().map(u32::from).collect(), 9);
        all[4].put_ext("Setembro".chars().map(u32::from).collect(), 9);
        all[4].put_base("września".chars().map(u32::from).collect(), 9);
        all[4].put_ext("września".chars().map(u32::from).collect(), 9);
        all[4].put_ext("WRZEŚNIA".chars().map(u32::from).collect(), 9);
        all[4].put_ext("Września".chars().map(u32::from).collect(), 9);
        all[4].put_base("eylül".chars().map(u32::from).collect(), 9);
        all[4].put_ext("eylül".chars().map(u32::from).collect(), 9);
        all[4].put_ext("EYLÜL".chars().map(u32::from).collect(), 9);
        all[4].put_ext("Eylül".chars().map(u32::from).collect(), 9);
        all[4].put_base("九月".chars().map(u32::from).collect(), 9);
        all[4].put_ext("九月".chars().map(u32::from).collect(), 9);
        all[4].put_base("sept".chars().map(u32::from).collect(), 9);
        all[4].put_ext("sept".chars().map(u32::from).collect(), 9);
        all[4].put_ext("SEPT".chars().map(u32::from).collect(), 9);
        all[4].put_ext("Sept".chars().map(u32::from).collect(), 9);
        all[4].put_base("oct".chars().map(u32::from).collect(), 10);
        all[4].put_ext("oct".chars().map(u32::from).collect(), 10);
        all[4].put_ext("OCT".chars().map(u32::from).collect(), 10);
        all[4].put_ext("Oct".chars().map(u32::from).collect(), 10);
        all[4].put_base("october".chars().map(u32::from).collect(), 10);
        all[4].put_ext("october".chars().map(u32::from).collect(), 10);
        all[4].put_ext("OCTOBER".chars().map(u32::from).collect(), 10);
        all[4].put_ext("October".chars().map(u32::from).collect(), 10);
        all[4].put_base("oktober".chars().map(u32::from).collect(), 10);
        all[4].put_ext("oktober".chars().map(u32::from).collect(), 10);
        all[4].put_ext("OKTOBER".chars().map(u32::from).collect(), 10);
        all[4].put_ext("Oktober".chars().map(u32::from).collect(), 10);
        all[4].put_base("octobre".chars().map(u32::from).collect(), 10);
        all[4].put_ext("octobre".chars().map(u32::from).collect(), 10);
        all[4].put_ext("OCTOBRE".chars().map(u32::from).collect(), 10);
        all[4].put_ext("Octobre".chars().map(u32::from).collect(), 10);
        all[4].put_base("ottobre".chars().map(u32::from).collect(), 10);
        all[4].put_ext("ottobre".chars().map(u32::from).collect(), 10);
        all[4].put_ext("OTTOBRE".chars().map(u32::from).collect(), 10);
        all[4].put_ext("Ottobre".chars().map(u32::from).collect(), 10);
        all[4].put_base("octubre".chars().map(u32::from).collect(), 10);
        all[4].put_ext("octubre".chars().map(u32::from).collect(), 10);
        all[4].put_ext("OCTUBRE".chars().map(u32::from).collect(), 10);
        all[4].put_ext("Octubre".chars().map(u32::from).collect(), 10);
        all[4].put_base("outubro".chars().map(u32::from).collect(), 10);
        all[4].put_ext("outubro".chars().map(u32::from).collect(), 10);
        all[4].put_ext("OUTUBRO".chars().map(u32::from).collect(), 10);
        all[4].put_ext("Outubro".chars().map(u32::from).collect(), 10);
        all[4].put_base("października".chars().map(u32::from).collect(), 10);
        all[4].put_ext("października".chars().map(u32::from).collect(), 10);
        all[4].put_ext("PAŹDZIERNIKA".chars().map(u32::from).collect(), 10);
        all[4].put_ext("Października".chars().map(u32::from).collect(), 10);
        all[4].put_base("ekim".chars().map(u32::from).collect(), 10);
        all[4].put_ext("ekim".chars().map(u32::from).collect(), 10);
        all[4].put_ext("EKIM".chars().map(u32::from).collect(), 10);
        all[4].put_ext("Ekim".chars().map(u32::from).collect(), 10);
        all[4].put_base("十月".chars().map(u32::from).collect(), 10);
        all[4].put_ext("十月".chars().map(u32::from).collect(), 10);
        all[4].put_base("nov".chars().map(u32::from).collect(), 11);
        all[4].put_ext("nov".chars().map(u32::from).collect(), 11);
        all[4].put_ext("NOV".chars().map(u32::from).collect(), 11);
        all[4].put_ext("Nov".chars().map(u32::from).collect(), 11);
        all[4].put_base("november".chars().map(u32::from).collect(), 11);
        all[4].put_ext("november".chars().map(u32::from).collect(), 11);
        all[4].put_ext("NOVEMBER".chars().map(u32::from).collect(), 11);
        all[4].put_ext("November".chars().map(u32::from).collect(), 11);
        all[4].put_base("novembre".chars().map(u32::from).collect(), 11);
        all[4].put_ext("novembre".chars().map(u32::from).collect(), 11);
        all[4].put_ext("NOVEMBRE".chars().map(u32::from).collect(), 11);
        all[4].put_ext("Novembre".chars().map(u32::from).collect(), 11);
        all[4].put_base("noviembre".chars().map(u32::from).collect(), 11);
        all[4].put_ext("noviembre".chars().map(u32::from).collect(), 11);
        all[4].put_ext("NOVIEMBRE".chars().map(u32::from).collect(), 11);
        all[4].put_ext("Noviembre".chars().map(u32::from).collect(), 11);
        all[4].put_base("novembro".chars().map(u32::from).collect(), 11);
        all[4].put_ext("novembro".chars().map(u32::from).collect(), 11);
        all[4].put_ext("NOVEMBRO".chars().map(u32::from).collect(), 11);
        all[4].put_ext("Novembro".chars().map(u32::from).collect(), 11);
        all[4].put_base("listopada".chars().map(u32::from).collect(), 11);
        all[4].put_ext("listopada".chars().map(u32::from).collect(), 11);
        all[4].put_ext("LISTOPADA".chars().map(u32::from).collect(), 11);
        all[4].put_ext("Listopada".chars().map(u32::from).collect(), 11);
        all[4].put_base("kasım".chars().map(u32::from).collect(), 11);
        all[4].put_ext("kasım".chars().map(u32::from).collect(), 11);
        all[4].put_ext("KASIM".chars().map(u32::from).collect(), 11);
        all[4].put_ext("Kasım".chars().map(u32::from).collect(), 11);
        all[4].put_base("十一月".chars().map(u32::from).collect(), 11);
        all[4].put_ext("十一月".chars().map(u32::from).collect(), 11);
        all[4].put_base("dec".chars().map(u32::from).collect(), 12);
        all[4].put_ext("dec".chars().map(u32::from).collect(), 12);
        all[4].put_ext("DEC".chars().map(u32::from).collect(), 12);
        all[4].put_ext("Dec".chars().map(u32::from).collect(), 12);
        all[4].put_base("december".chars().map(u32::from).collect(), 12);
        all[4].put_ext("december".chars().map(u32::from).collect(), 12);
        all[4].put_ext("DECEMBER".chars().map(u32::from).collect(), 12);
        all[4].put_ext("December".chars().map(u32::from).collect(), 12);
        all[4].put_base("dezember".chars().map(u32::from).collect(), 12);
        all[4].put_ext("dezember".chars().map(u32::from).collect(), 12);
        all[4].put_ext("DEZEMBER".chars().map(u32::from).collect(), 12);
        all[4].put_ext("Dezember".chars().map(u32::from).collect(), 12);
        all[4].put_base("décembre".chars().map(u32::from).collect(), 12);
        all[4].put_ext("décembre".chars().map(u32::from).collect(), 12);
        all[4].put_ext("DÉCEMBRE".chars().map(u32::from).collect(), 12);
        all[4].put_ext("Décembre".chars().map(u32::from).collect(), 12);
        all[4].put_base("dicembre".chars().map(u32::from).collect(), 12);
        all[4].put_ext("dicembre".chars().map(u32::from).collect(), 12);
        all[4].put_ext("DICEMBRE".chars().map(u32::from).collect(), 12);
        all[4].put_ext("Dicembre".chars().map(u32::from).collect(), 12);
        all[4].put_base("diciembre".chars().map(u32::from).collect(), 12);
        all[4].put_ext("diciembre".chars().map(u32::from).collect(), 12);
        all[4].put_ext("DICIEMBRE".chars().map(u32::from).collect(), 12);
        all[4].put_ext("Diciembre".chars().map(u32::from).collect(), 12);
        all[4].put_base("dezembro".chars().map(u32::from).collect(), 12);
        all[4].put_ext("dezembro".chars().map(u32::from).collect(), 12);
        all[4].put_ext("DEZEMBRO".chars().map(u32::from).collect(), 12);
        all[4].put_ext("Dezembro".chars().map(u32::from).collect(), 12);
        all[4].put_base("grudnia".chars().map(u32::from).collect(), 12);
        all[4].put_ext("grudnia".chars().map(u32::from).collect(), 12);
        all[4].put_ext("GRUDNIA".chars().map(u32::from).collect(), 12);
        all[4].put_ext("Grudnia".chars().map(u32::from).collect(), 12);
        all[4].put_base("aralık".chars().map(u32::from).collect(), 12);
        all[4].put_ext("aralık".chars().map(u32::from).collect(), 12);
        all[4].put_ext("ARALIK".chars().map(u32::from).collect(), 12);
        all[4].put_ext("Aralık".chars().map(u32::from).collect(), 12);
        all[4].put_base("十二月".chars().map(u32::from).collect(), 12);
        all[4].put_ext("十二月".chars().map(u32::from).collect(), 12);
        all[5].put_base("mon".chars().map(u32::from).collect(), 0);
        all[5].put_ext("mon".chars().map(u32::from).collect(), 0);
        all[5].put_ext("MON".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Mon".chars().map(u32::from).collect(), 0);
        all[5].put_base("monday".chars().map(u32::from).collect(), 0);
        all[5].put_ext("monday".chars().map(u32::from).collect(), 0);
        all[5].put_ext("MONDAY".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Monday".chars().map(u32::from).collect(), 0);
        all[5].put_base("montag".chars().map(u32::from).collect(), 0);
        all[5].put_ext("montag".chars().map(u32::from).collect(), 0);
        all[5].put_ext("MONTAG".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Montag".chars().map(u32::from).collect(), 0);
        all[5].put_base("lundi".chars().map(u32::from).collect(), 0);
        all[5].put_ext("lundi".chars().map(u32::from).collect(), 0);
        all[5].put_ext("LUNDI".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Lundi".chars().map(u32::from).collect(), 0);
        all[5].put_base("lunedì".chars().map(u32::from).collect(), 0);
        all[5].put_ext("lunedì".chars().map(u32::from).collect(), 0);
        all[5].put_ext("LUNEDÌ".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Lunedì".chars().map(u32::from).collect(), 0);
        all[5].put_base("lunes".chars().map(u32::from).collect(), 0);
        all[5].put_ext("lunes".chars().map(u32::from).collect(), 0);
        all[5].put_ext("LUNES".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Lunes".chars().map(u32::from).collect(), 0);
        all[5].put_base("maandag".chars().map(u32::from).collect(), 0);
        all[5].put_ext("maandag".chars().map(u32::from).collect(), 0);
        all[5].put_ext("MAANDAG".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Maandag".chars().map(u32::from).collect(), 0);
        all[5].put_base("måndag".chars().map(u32::from).collect(), 0);
        all[5].put_ext("måndag".chars().map(u32::from).collect(), 0);
        all[5].put_ext("MÅNDAG".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Måndag".chars().map(u32::from).collect(), 0);
        all[5].put_base("poniedziałek".chars().map(u32::from).collect(), 0);
        all[5].put_ext("poniedziałek".chars().map(u32::from).collect(), 0);
        all[5].put_ext("PONIEDZIAŁEK".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Poniedziałek".chars().map(u32::from).collect(), 0);
        all[5].put_base("pazartesi".chars().map(u32::from).collect(), 0);
        all[5].put_ext("pazartesi".chars().map(u32::from).collect(), 0);
        all[5].put_ext("PAZARTESI".chars().map(u32::from).collect(), 0);
        all[5].put_ext("Pazartesi".chars().map(u32::from).collect(), 0);
        all[5].put_base("星期一".chars().map(u32::from).collect(), 0);
        all[5].put_ext("星期一".chars().map(u32::from).collect(), 0);
        all[5].put_base("周一".chars().map(u32::from).collect(), 0);
        all[5].put_ext("周一".chars().map(u32::from).collect(), 0);
        all[5].put_base("tue".chars().map(u32::from).collect(), 1);
        all[5].put_ext("tue".chars().map(u32::from).collect(), 1);
        all[5].put_ext("TUE".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Tue".chars().map(u32::from).collect(), 1);
        all[5].put_base("tuesday".chars().map(u32::from).collect(), 1);
        all[5].put_ext("tuesday".chars().map(u32::from).collect(), 1);
        all[5].put_ext("TUESDAY".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Tuesday".chars().map(u32::from).collect(), 1);
        all[5].put_base("dienstag".chars().map(u32::from).collect(), 1);
        all[5].put_ext("dienstag".chars().map(u32::from).collect(), 1);
        all[5].put_ext("DIENSTAG".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Dienstag".chars().map(u32::from).collect(), 1);
        all[5].put_base("mardi".chars().map(u32::from).collect(), 1);
        all[5].put_ext("mardi".chars().map(u32::from).collect(), 1);
        all[5].put_ext("MARDI".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Mardi".chars().map(u32::from).collect(), 1);
        all[5].put_base("martedì".chars().map(u32::from).collect(), 1);
        all[5].put_ext("martedì".chars().map(u32::from).collect(), 1);
        all[5].put_ext("MARTEDÌ".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Martedì".chars().map(u32::from).collect(), 1);
        all[5].put_base("martes".chars().map(u32::from).collect(), 1);
        all[5].put_ext("martes".chars().map(u32::from).collect(), 1);
        all[5].put_ext("MARTES".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Martes".chars().map(u32::from).collect(), 1);
        all[5].put_base("dinsdag".chars().map(u32::from).collect(), 1);
        all[5].put_ext("dinsdag".chars().map(u32::from).collect(), 1);
        all[5].put_ext("DINSDAG".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Dinsdag".chars().map(u32::from).collect(), 1);
        all[5].put_base("tisdag".chars().map(u32::from).collect(), 1);
        all[5].put_ext("tisdag".chars().map(u32::from).collect(), 1);
        all[5].put_ext("TISDAG".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Tisdag".chars().map(u32::from).collect(), 1);
        all[5].put_base("wtorek".chars().map(u32::from).collect(), 1);
        all[5].put_ext("wtorek".chars().map(u32::from).collect(), 1);
        all[5].put_ext("WTOREK".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Wtorek".chars().map(u32::from).collect(), 1);
        all[5].put_base("salı".chars().map(u32::from).collect(), 1);
        all[5].put_ext("salı".chars().map(u32::from).collect(), 1);
        all[5].put_ext("SALI".chars().map(u32::from).collect(), 1);
        all[5].put_ext("Salı".chars().map(u32::from).collect(), 1);
        all[5].put_base("星期二".chars().map(u32::from).collect(), 1);
        all[5].put_ext("星期二".chars().map(u32::from).collect(), 1);
        all[5].put_base("周二".chars().map(u32::from).collect(), 1);
        all[5].put_ext("周二".chars().map(u32::from).collect(), 1);
        all[5].put_base("wed".chars().map(u32::from).collect(), 2);
        all[5].put_ext("wed".chars().map(u32::from).collect(), 2);
        all[5].put_ext("WED".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Wed".chars().map(u32::from).collect(), 2);
        all[5].put_base("wednesday".chars().map(u32::from).collect(), 2);
        all[5].put_ext("wednesday".chars().map(u32::from).collect(), 2);
        all[5].put_ext("WEDNESDAY".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Wednesday".chars().map(u32::from).collect(), 2);
        all[5].put_base("mittwoch".chars().map(u32::from).collect(), 2);
        all[5].put_ext("mittwoch".chars().map(u32::from).collect(), 2);
        all[5].put_ext("MITTWOCH".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Mittwoch".chars().map(u32::from).collect(), 2);
        all[5].put_base("mercredi".chars().map(u32::from).collect(), 2);
        all[5].put_ext("mercredi".chars().map(u32::from).collect(), 2);
        all[5].put_ext("MERCREDI".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Mercredi".chars().map(u32::from).collect(), 2);
        all[5].put_base("mercoledì".chars().map(u32::from).collect(), 2);
        all[5].put_ext("mercoledì".chars().map(u32::from).collect(), 2);
        all[5].put_ext("MERCOLEDÌ".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Mercoledì".chars().map(u32::from).collect(), 2);
        all[5].put_base("miércoles".chars().map(u32::from).collect(), 2);
        all[5].put_ext("miércoles".chars().map(u32::from).collect(), 2);
        all[5].put_ext("MIÉRCOLES".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Miércoles".chars().map(u32::from).collect(), 2);
        all[5].put_base("woensdag".chars().map(u32::from).collect(), 2);
        all[5].put_ext("woensdag".chars().map(u32::from).collect(), 2);
        all[5].put_ext("WOENSDAG".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Woensdag".chars().map(u32::from).collect(), 2);
        all[5].put_base("onsdag".chars().map(u32::from).collect(), 2);
        all[5].put_ext("onsdag".chars().map(u32::from).collect(), 2);
        all[5].put_ext("ONSDAG".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Onsdag".chars().map(u32::from).collect(), 2);
        all[5].put_base("środa".chars().map(u32::from).collect(), 2);
        all[5].put_ext("środa".chars().map(u32::from).collect(), 2);
        all[5].put_ext("ŚRODA".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Środa".chars().map(u32::from).collect(), 2);
        all[5].put_base("çarşamba".chars().map(u32::from).collect(), 2);
        all[5].put_ext("çarşamba".chars().map(u32::from).collect(), 2);
        all[5].put_ext("ÇARŞAMBA".chars().map(u32::from).collect(), 2);
        all[5].put_ext("Çarşamba".chars().map(u32::from).collect(), 2);
        all[5].put_base("星期三".chars().map(u32::from).collect(), 2);
        all[5].put_ext("星期三".chars().map(u32::from).collect(), 2);
        all[5].put_base("周三".chars().map(u32::from).collect(), 2);
        all[5].put_ext("周三".chars().map(u32::from).collect(), 2);
        all[5].put_base("thu".chars().map(u32::from).collect(), 3);
        all[5].put_ext("thu".chars().map(u32::from).collect(), 3);
        all[5].put_ext("THU".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Thu".chars().map(u32::from).collect(), 3);
        all[5].put_base("thursday".chars().map(u32::from).collect(), 3);
        all[5].put_ext("thursday".chars().map(u32::from).collect(), 3);
        all[5].put_ext("THURSDAY".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Thursday".chars().map(u32::from).collect(), 3);
        all[5].put_base("donnerstag".chars().map(u32::from).collect(), 3);
        all[5].put_ext("donnerstag".chars().map(u32::from).collect(), 3);
        all[5].put_ext("DONNERSTAG".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Donnerstag".chars().map(u32::from).collect(), 3);
        all[5].put_base("jeudi".chars().map(u32::from).collect(), 3);
        all[5].put_ext("jeudi".chars().map(u32::from).collect(), 3);
        all[5].put_ext("JEUDI".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Jeudi".chars().map(u32::from).collect(), 3);
        all[5].put_base("giovedì".chars().map(u32::from).collect(), 3);
        all[5].put_ext("giovedì".chars().map(u32::from).collect(), 3);
        all[5].put_ext("GIOVEDÌ".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Giovedì".chars().map(u32::from).collect(), 3);
        all[5].put_base("jueves".chars().map(u32::from).collect(), 3);
        all[5].put_ext("jueves".chars().map(u32::from).collect(), 3);
        all[5].put_ext("JUEVES".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Jueves".chars().map(u32::from).collect(), 3);
        all[5].put_base("donderdag".chars().map(u32::from).collect(), 3);
        all[5].put_ext("donderdag".chars().map(u32::from).collect(), 3);
        all[5].put_ext("DONDERDAG".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Donderdag".chars().map(u32::from).collect(), 3);
        all[5].put_base("torsdag".chars().map(u32::from).collect(), 3);
        all[5].put_ext("torsdag".chars().map(u32::from).collect(), 3);
        all[5].put_ext("TORSDAG".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Torsdag".chars().map(u32::from).collect(), 3);
        all[5].put_base("czwartek".chars().map(u32::from).collect(), 3);
        all[5].put_ext("czwartek".chars().map(u32::from).collect(), 3);
        all[5].put_ext("CZWARTEK".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Czwartek".chars().map(u32::from).collect(), 3);
        all[5].put_base("perşembe".chars().map(u32::from).collect(), 3);
        all[5].put_ext("perşembe".chars().map(u32::from).collect(), 3);
        all[5].put_ext("PERŞEMBE".chars().map(u32::from).collect(), 3);
        all[5].put_ext("Perşembe".chars().map(u32::from).collect(), 3);
        all[5].put_base("星期四".chars().map(u32::from).collect(), 3);
        all[5].put_ext("星期四".chars().map(u32::from).collect(), 3);
        all[5].put_base("周四".chars().map(u32::from).collect(), 3);
        all[5].put_ext("周四".chars().map(u32::from).collect(), 3);
        all[5].put_base("fri".chars().map(u32::from).collect(), 4);
        all[5].put_ext("fri".chars().map(u32::from).collect(), 4);
        all[5].put_ext("FRI".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Fri".chars().map(u32::from).collect(), 4);
        all[5].put_base("friday".chars().map(u32::from).collect(), 4);
        all[5].put_ext("friday".chars().map(u32::from).collect(), 4);
        all[5].put_ext("FRIDAY".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Friday".chars().map(u32::from).collect(), 4);
        all[5].put_base("freitag".chars().map(u32::from).collect(), 4);
        all[5].put_ext("freitag".chars().map(u32::from).collect(), 4);
        all[5].put_ext("FREITAG".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Freitag".chars().map(u32::from).collect(), 4);
        all[5].put_base("vendredi".chars().map(u32::from).collect(), 4);
        all[5].put_ext("vendredi".chars().map(u32::from).collect(), 4);
        all[5].put_ext("VENDREDI".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Vendredi".chars().map(u32::from).collect(), 4);
        all[5].put_base("venerdì".chars().map(u32::from).collect(), 4);
        all[5].put_ext("venerdì".chars().map(u32::from).collect(), 4);
        all[5].put_ext("VENERDÌ".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Venerdì".chars().map(u32::from).collect(), 4);
        all[5].put_base("viernes".chars().map(u32::from).collect(), 4);
        all[5].put_ext("viernes".chars().map(u32::from).collect(), 4);
        all[5].put_ext("VIERNES".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Viernes".chars().map(u32::from).collect(), 4);
        all[5].put_base("vrijdag".chars().map(u32::from).collect(), 4);
        all[5].put_ext("vrijdag".chars().map(u32::from).collect(), 4);
        all[5].put_ext("VRIJDAG".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Vrijdag".chars().map(u32::from).collect(), 4);
        all[5].put_base("fredag".chars().map(u32::from).collect(), 4);
        all[5].put_ext("fredag".chars().map(u32::from).collect(), 4);
        all[5].put_ext("FREDAG".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Fredag".chars().map(u32::from).collect(), 4);
        all[5].put_base("piątek".chars().map(u32::from).collect(), 4);
        all[5].put_ext("piątek".chars().map(u32::from).collect(), 4);
        all[5].put_ext("PIĄTEK".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Piątek".chars().map(u32::from).collect(), 4);
        all[5].put_base("cuma".chars().map(u32::from).collect(), 4);
        all[5].put_ext("cuma".chars().map(u32::from).collect(), 4);
        all[5].put_ext("CUMA".chars().map(u32::from).collect(), 4);
        all[5].put_ext("Cuma".chars().map(u32::from).collect(), 4);
        all[5].put_base("星期五".chars().map(u32::from).collect(), 4);
        all[5].put_ext("星期五".chars().map(u32::from).collect(), 4);
        all[5].put_base("周五".chars().map(u32::from).collect(), 4);
        all[5].put_ext("周五".chars().map(u32::from).collect(), 4);
        all[5].put_base("sat".chars().map(u32::from).collect(), 5);
        all[5].put_ext("sat".chars().map(u32::from).collect(), 5);
        all[5].put_ext("SAT".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Sat".chars().map(u32::from).collect(), 5);
        all[5].put_base("saturday".chars().map(u32::from).collect(), 5);
        all[5].put_ext("saturday".chars().map(u32::from).collect(), 5);
        all[5].put_ext("SATURDAY".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Saturday".chars().map(u32::from).collect(), 5);
        all[5].put_base("samstag".chars().map(u32::from).collect(), 5);
        all[5].put_ext("samstag".chars().map(u32::from).collect(), 5);
        all[5].put_ext("SAMSTAG".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Samstag".chars().map(u32::from).collect(), 5);
        all[5].put_base("samedi".chars().map(u32::from).collect(), 5);
        all[5].put_ext("samedi".chars().map(u32::from).collect(), 5);
        all[5].put_ext("SAMEDI".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Samedi".chars().map(u32::from).collect(), 5);
        all[5].put_base("sabato".chars().map(u32::from).collect(), 5);
        all[5].put_ext("sabato".chars().map(u32::from).collect(), 5);
        all[5].put_ext("SABATO".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Sabato".chars().map(u32::from).collect(), 5);
        all[5].put_base("sábado".chars().map(u32::from).collect(), 5);
        all[5].put_ext("sábado".chars().map(u32::from).collect(), 5);
        all[5].put_ext("SÁBADO".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Sábado".chars().map(u32::from).collect(), 5);
        all[5].put_base("zaterdag".chars().map(u32::from).collect(), 5);
        all[5].put_ext("zaterdag".chars().map(u32::from).collect(), 5);
        all[5].put_ext("ZATERDAG".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Zaterdag".chars().map(u32::from).collect(), 5);
        all[5].put_base("lördag".chars().map(u32::from).collect(), 5);
        all[5].put_ext("lördag".chars().map(u32::from).collect(), 5);
        all[5].put_ext("LÖRDAG".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Lördag".chars().map(u32::from).collect(), 5);
        all[5].put_base("sobota".chars().map(u32::from).collect(), 5);
        all[5].put_ext("sobota".chars().map(u32::from).collect(), 5);
        all[5].put_ext("SOBOTA".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Sobota".chars().map(u32::from).collect(), 5);
        all[5].put_base("cumartesi".chars().map(u32::from).collect(), 5);
        all[5].put_ext("cumartesi".chars().map(u32::from).collect(), 5);
        all[5].put_ext("CUMARTESI".chars().map(u32::from).collect(), 5);
        all[5].put_ext("Cumartesi".chars().map(u32::from).collect(), 5);
        all[5].put_base("星期六".chars().map(u32::from).collect(), 5);
        all[5].put_ext("星期六".chars().map(u32::from).collect(), 5);
        all[5].put_base("周六".chars().map(u32::from).collect(), 5);
        all[5].put_ext("周六".chars().map(u32::from).collect(), 5);
        all[5].put_base("sun".chars().map(u32::from).collect(), 6);
        all[5].put_ext("sun".chars().map(u32::from).collect(), 6);
        all[5].put_ext("SUN".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Sun".chars().map(u32::from).collect(), 6);
        all[5].put_base("sunday".chars().map(u32::from).collect(), 6);
        all[5].put_ext("sunday".chars().map(u32::from).collect(), 6);
        all[5].put_ext("SUNDAY".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Sunday".chars().map(u32::from).collect(), 6);
        all[5].put_base("sonntag".chars().map(u32::from).collect(), 6);
        all[5].put_ext("sonntag".chars().map(u32::from).collect(), 6);
        all[5].put_ext("SONNTAG".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Sonntag".chars().map(u32::from).collect(), 6);
        all[5].put_base("dimanche".chars().map(u32::from).collect(), 6);
        all[5].put_ext("dimanche".chars().map(u32::from).collect(), 6);
        all[5].put_ext("DIMANCHE".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Dimanche".chars().map(u32::from).collect(), 6);
        all[5].put_base("domenica".chars().map(u32::from).collect(), 6);
        all[5].put_ext("domenica".chars().map(u32::from).collect(), 6);
        all[5].put_ext("DOMENICA".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Domenica".chars().map(u32::from).collect(), 6);
        all[5].put_base("domingo".chars().map(u32::from).collect(), 6);
        all[5].put_ext("domingo".chars().map(u32::from).collect(), 6);
        all[5].put_ext("DOMINGO".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Domingo".chars().map(u32::from).collect(), 6);
        all[5].put_base("zondag".chars().map(u32::from).collect(), 6);
        all[5].put_ext("zondag".chars().map(u32::from).collect(), 6);
        all[5].put_ext("ZONDAG".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Zondag".chars().map(u32::from).collect(), 6);
        all[5].put_base("söndag".chars().map(u32::from).collect(), 6);
        all[5].put_ext("söndag".chars().map(u32::from).collect(), 6);
        all[5].put_ext("SÖNDAG".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Söndag".chars().map(u32::from).collect(), 6);
        all[5].put_base("niedziela".chars().map(u32::from).collect(), 6);
        all[5].put_ext("niedziela".chars().map(u32::from).collect(), 6);
        all[5].put_ext("NIEDZIELA".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Niedziela".chars().map(u32::from).collect(), 6);
        all[5].put_base("pazar".chars().map(u32::from).collect(), 6);
        all[5].put_ext("pazar".chars().map(u32::from).collect(), 6);
        all[5].put_ext("PAZAR".chars().map(u32::from).collect(), 6);
        all[5].put_ext("Pazar".chars().map(u32::from).collect(), 6);
        all[5].put_base("星期日".chars().map(u32::from).collect(), 6);
        all[5].put_ext("星期日".chars().map(u32::from).collect(), 6);
        all[5].put_base("周日".chars().map(u32::from).collect(), 6);
        all[5].put_ext("周日".chars().map(u32::from).collect(), 6);
        all[6].put_base("h".chars().map(u32::from).collect(), 0);
        all[6].put_ext("h".chars().map(u32::from).collect(), 0);
        all[6].put_ext("H".chars().map(u32::from).collect(), 0);
        all[6].put_base("hour".chars().map(u32::from).collect(), 0);
        all[6].put_ext("hour".chars().map(u32::from).collect(), 0);
        all[6].put_ext("HOUR".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Hour".chars().map(u32::from).collect(), 0);
        all[6].put_base("stunde".chars().map(u32::from).collect(), 0);
        all[6].put_ext("stunde".chars().map(u32::from).collect(), 0);
        all[6].put_ext("STUNDE".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Stunde".chars().map(u32::from).collect(), 0);
        all[6].put_base("heure".chars().map(u32::from).collect(), 0);
        all[6].put_ext("heure".chars().map(u32::from).collect(), 0);
        all[6].put_ext("HEURE".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Heure".chars().map(u32::from).collect(), 0);
        all[6].put_base("ora".chars().map(u32::from).collect(), 0);
        all[6].put_ext("ora".chars().map(u32::from).collect(), 0);
        all[6].put_ext("ORA".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Ora".chars().map(u32::from).collect(), 0);
        all[6].put_base("hora".chars().map(u32::from).collect(), 0);
        all[6].put_ext("hora".chars().map(u32::from).collect(), 0);
        all[6].put_ext("HORA".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Hora".chars().map(u32::from).collect(), 0);
        all[6].put_base("uur".chars().map(u32::from).collect(), 0);
        all[6].put_ext("uur".chars().map(u32::from).collect(), 0);
        all[6].put_ext("UUR".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Uur".chars().map(u32::from).collect(), 0);
        all[6].put_base("timme".chars().map(u32::from).collect(), 0);
        all[6].put_ext("timme".chars().map(u32::from).collect(), 0);
        all[6].put_ext("TIMME".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Timme".chars().map(u32::from).collect(), 0);
        all[6].put_base("godzina".chars().map(u32::from).collect(), 0);
        all[6].put_ext("godzina".chars().map(u32::from).collect(), 0);
        all[6].put_ext("GODZINA".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Godzina".chars().map(u32::from).collect(), 0);
        all[6].put_base("saat".chars().map(u32::from).collect(), 0);
        all[6].put_ext("saat".chars().map(u32::from).collect(), 0);
        all[6].put_ext("SAAT".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Saat".chars().map(u32::from).collect(), 0);
        all[6].put_base("时".chars().map(u32::from).collect(), 0);
        all[6].put_ext("时".chars().map(u32::from).collect(), 0);
        all[6].put_base("hr".chars().map(u32::from).collect(), 0);
        all[6].put_ext("hr".chars().map(u32::from).collect(), 0);
        all[6].put_ext("HR".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Hr".chars().map(u32::from).collect(), 0);
        all[6].put_base("hours".chars().map(u32::from).collect(), 0);
        all[6].put_ext("hours".chars().map(u32::from).collect(), 0);
        all[6].put_ext("HOURS".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Hours".chars().map(u32::from).collect(), 0);
        all[6].put_base("stunden".chars().map(u32::from).collect(), 0);
        all[6].put_ext("stunden".chars().map(u32::from).collect(), 0);
        all[6].put_ext("STUNDEN".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Stunden".chars().map(u32::from).collect(), 0);
        all[6].put_base("heures".chars().map(u32::from).collect(), 0);
        all[6].put_ext("heures".chars().map(u32::from).collect(), 0);
        all[6].put_ext("HEURES".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Heures".chars().map(u32::from).collect(), 0);
        all[6].put_base("ore".chars().map(u32::from).collect(), 0);
        all[6].put_ext("ore".chars().map(u32::from).collect(), 0);
        all[6].put_ext("ORE".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Ore".chars().map(u32::from).collect(), 0);
        all[6].put_base("horas".chars().map(u32::from).collect(), 0);
        all[6].put_ext("horas".chars().map(u32::from).collect(), 0);
        all[6].put_ext("HORAS".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Horas".chars().map(u32::from).collect(), 0);
        all[6].put_base("uren".chars().map(u32::from).collect(), 0);
        all[6].put_ext("uren".chars().map(u32::from).collect(), 0);
        all[6].put_ext("UREN".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Uren".chars().map(u32::from).collect(), 0);
        all[6].put_base("timmar".chars().map(u32::from).collect(), 0);
        all[6].put_ext("timmar".chars().map(u32::from).collect(), 0);
        all[6].put_ext("TIMMAR".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Timmar".chars().map(u32::from).collect(), 0);
        all[6].put_base("godziny".chars().map(u32::from).collect(), 0);
        all[6].put_ext("godziny".chars().map(u32::from).collect(), 0);
        all[6].put_ext("GODZINY".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Godziny".chars().map(u32::from).collect(), 0);
        all[6].put_base("saatler".chars().map(u32::from).collect(), 0);
        all[6].put_ext("saatler".chars().map(u32::from).collect(), 0);
        all[6].put_ext("SAATLER".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Saatler".chars().map(u32::from).collect(), 0);
        all[6].put_base("小时".chars().map(u32::from).collect(), 0);
        all[6].put_ext("小时".chars().map(u32::from).collect(), 0);
        all[6].put_base("m".chars().map(u32::from).collect(), 1);
        all[6].put_ext("m".chars().map(u32::from).collect(), 1);
        all[6].put_ext("M".chars().map(u32::from).collect(), 1);
        all[6].put_base("minute".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minute".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUTE".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minute".chars().map(u32::from).collect(), 1);
        all[6].put_base("minuto".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minuto".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUTO".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minuto".chars().map(u32::from).collect(), 1);
        all[6].put_base("minuut".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minuut".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUUT".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minuut".chars().map(u32::from).collect(), 1);
        all[6].put_base("minut".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minut".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUT".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minut".chars().map(u32::from).collect(), 1);
        all[6].put_base("minuta".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minuta".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUTA".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minuta".chars().map(u32::from).collect(), 1);
        all[6].put_base("dakika".chars().map(u32::from).collect(), 1);
        all[6].put_ext("dakika".chars().map(u32::from).collect(), 1);
        all[6].put_ext("DAKIKA".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Dakika".chars().map(u32::from).collect(), 1);
        all[6].put_base("分".chars().map(u32::from).collect(), 1);
        all[6].put_ext("分".chars().map(u32::from).collect(), 1);
        all[6].put_base("min".chars().map(u32::from).collect(), 1);
        all[6].put_ext("min".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MIN".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Min".chars().map(u32::from).collect(), 1);
        all[6].put_base("minutes".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minutes".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUTES".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minutes".chars().map(u32::from).collect(), 1);
        all[6].put_base("minuten".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minuten".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUTEN".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minuten".chars().map(u32::from).collect(), 1);
        all[6].put_base("minuti".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minuti".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUTI".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minuti".chars().map(u32::from).collect(), 1);
        all[6].put_base("minutos".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minutos".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUTOS".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minutos".chars().map(u32::from).collect(), 1);
        all[6].put_base("minuter".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minuter".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUTER".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minuter".chars().map(u32::from).collect(), 1);
        all[6].put_base("minuty".chars().map(u32::from).collect(), 1);
        all[6].put_ext("minuty".chars().map(u32::from).collect(), 1);
        all[6].put_ext("MINUTY".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Minuty".chars().map(u32::from).collect(), 1);
        all[6].put_base("dakikalar".chars().map(u32::from).collect(), 1);
        all[6].put_ext("dakikalar".chars().map(u32::from).collect(), 1);
        all[6].put_ext("DAKIKALAR".chars().map(u32::from).collect(), 1);
        all[6].put_ext("Dakikalar".chars().map(u32::from).collect(), 1);
        all[6].put_base("分钟".chars().map(u32::from).collect(), 1);
        all[6].put_ext("分钟".chars().map(u32::from).collect(), 1);
        all[6].put_base("s".chars().map(u32::from).collect(), 2);
        all[6].put_ext("s".chars().map(u32::from).collect(), 2);
        all[6].put_ext("S".chars().map(u32::from).collect(), 2);
        all[6].put_base("second".chars().map(u32::from).collect(), 2);
        all[6].put_ext("second".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SECOND".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Second".chars().map(u32::from).collect(), 2);
        all[6].put_base("sekunde".chars().map(u32::from).collect(), 2);
        all[6].put_ext("sekunde".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SEKUNDE".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Sekunde".chars().map(u32::from).collect(), 2);
        all[6].put_base("seconde".chars().map(u32::from).collect(), 2);
        all[6].put_ext("seconde".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SECONDE".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Seconde".chars().map(u32::from).collect(), 2);
        all[6].put_base("secondo".chars().map(u32::from).collect(), 2);
        all[6].put_ext("secondo".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SECONDO".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Secondo".chars().map(u32::from).collect(), 2);
        all[6].put_base("segundo".chars().map(u32::from).collect(), 2);
        all[6].put_ext("segundo".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SEGUNDO".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Segundo".chars().map(u32::from).collect(), 2);
        all[6].put_base("sekund".chars().map(u32::from).collect(), 2);
        all[6].put_ext("sekund".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SEKUND".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Sekund".chars().map(u32::from).collect(), 2);
        all[6].put_base("sekunda".chars().map(u32::from).collect(), 2);
        all[6].put_ext("sekunda".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SEKUNDA".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Sekunda".chars().map(u32::from).collect(), 2);
        all[6].put_base("saniye".chars().map(u32::from).collect(), 2);
        all[6].put_ext("saniye".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SANIYE".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Saniye".chars().map(u32::from).collect(), 2);
        all[6].put_base("秒".chars().map(u32::from).collect(), 2);
        all[6].put_ext("秒".chars().map(u32::from).collect(), 2);
        all[6].put_base("sec".chars().map(u32::from).collect(), 2);
        all[6].put_ext("sec".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SEC".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Sec".chars().map(u32::from).collect(), 2);
        all[6].put_base("seconds".chars().map(u32::from).collect(), 2);
        all[6].put_ext("seconds".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SECONDS".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Seconds".chars().map(u32::from).collect(), 2);
        all[6].put_base("sekunden".chars().map(u32::from).collect(), 2);
        all[6].put_ext("sekunden".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SEKUNDEN".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Sekunden".chars().map(u32::from).collect(), 2);
        all[6].put_base("secondes".chars().map(u32::from).collect(), 2);
        all[6].put_ext("secondes".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SECONDES".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Secondes".chars().map(u32::from).collect(), 2);
        all[6].put_base("secondi".chars().map(u32::from).collect(), 2);
        all[6].put_ext("secondi".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SECONDI".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Secondi".chars().map(u32::from).collect(), 2);
        all[6].put_base("segundos".chars().map(u32::from).collect(), 2);
        all[6].put_ext("segundos".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SEGUNDOS".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Segundos".chars().map(u32::from).collect(), 2);
        all[6].put_base("seconden".chars().map(u32::from).collect(), 2);
        all[6].put_ext("seconden".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SECONDEN".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Seconden".chars().map(u32::from).collect(), 2);
        all[6].put_base("sekunder".chars().map(u32::from).collect(), 2);
        all[6].put_ext("sekunder".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SEKUNDER".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Sekunder".chars().map(u32::from).collect(), 2);
        all[6].put_base("sekundy".chars().map(u32::from).collect(), 2);
        all[6].put_ext("sekundy".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SEKUNDY".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Sekundy".chars().map(u32::from).collect(), 2);
        all[6].put_base("saniyeler".chars().map(u32::from).collect(), 2);
        all[6].put_ext("saniyeler".chars().map(u32::from).collect(), 2);
        all[6].put_ext("SANIYELER".chars().map(u32::from).collect(), 2);
        all[6].put_ext("Saniyeler".chars().map(u32::from).collect(), 2);
        all[6].put_base("godzin".chars().map(u32::from).collect(), 0);
        all[6].put_ext("godzin".chars().map(u32::from).collect(), 0);
        all[6].put_ext("GODZIN".chars().map(u32::from).collect(), 0);
        all[6].put_ext("Godzin".chars().map(u32::from).collect(), 0);
        all[7].put_base("a".chars().map(u32::from).collect(), 0);
        all[7].put_ext("a".chars().map(u32::from).collect(), 0);
        all[7].put_ext("A".chars().map(u32::from).collect(), 0);
        all[7].put_base("am".chars().map(u32::from).collect(), 0);
        all[7].put_ext("am".chars().map(u32::from).collect(), 0);
        all[7].put_ext("AM".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Am".chars().map(u32::from).collect(), 0);
        all[7].put_base("morning".chars().map(u32::from).collect(), 0);
        all[7].put_ext("morning".chars().map(u32::from).collect(), 0);
        all[7].put_ext("MORNING".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Morning".chars().map(u32::from).collect(), 0);
        all[7].put_base("morgen".chars().map(u32::from).collect(), 0);
        all[7].put_ext("morgen".chars().map(u32::from).collect(), 0);
        all[7].put_ext("MORGEN".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Morgen".chars().map(u32::from).collect(), 0);
        all[7].put_base("mattina".chars().map(u32::from).collect(), 0);
        all[7].put_ext("mattina".chars().map(u32::from).collect(), 0);
        all[7].put_ext("MATTINA".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Mattina".chars().map(u32::from).collect(), 0);
        all[7].put_base("mañana".chars().map(u32::from).collect(), 0);
        all[7].put_ext("mañana".chars().map(u32::from).collect(), 0);
        all[7].put_ext("MAÑANA".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Mañana".chars().map(u32::from).collect(), 0);
        all[7].put_base("manhã".chars().map(u32::from).collect(), 0);
        all[7].put_ext("manhã".chars().map(u32::from).collect(), 0);
        all[7].put_ext("MANHÃ".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Manhã".chars().map(u32::from).collect(), 0);
        all[7].put_base("ochtend".chars().map(u32::from).collect(), 0);
        all[7].put_ext("ochtend".chars().map(u32::from).collect(), 0);
        all[7].put_ext("OCHTEND".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Ochtend".chars().map(u32::from).collect(), 0);
        all[7].put_base("morgon".chars().map(u32::from).collect(), 0);
        all[7].put_ext("morgon".chars().map(u32::from).collect(), 0);
        all[7].put_ext("MORGON".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Morgon".chars().map(u32::from).collect(), 0);
        all[7].put_base("rano".chars().map(u32::from).collect(), 0);
        all[7].put_ext("rano".chars().map(u32::from).collect(), 0);
        all[7].put_ext("RANO".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Rano".chars().map(u32::from).collect(), 0);
        all[7].put_base("sabah".chars().map(u32::from).collect(), 0);
        all[7].put_ext("sabah".chars().map(u32::from).collect(), 0);
        all[7].put_ext("SABAH".chars().map(u32::from).collect(), 0);
        all[7].put_ext("Sabah".chars().map(u32::from).collect(), 0);
        all[7].put_base("上午".chars().map(u32::from).collect(), 0);
        all[7].put_ext("上午".chars().map(u32::from).collect(), 0);
        all[7].put_base("p".chars().map(u32::from).collect(), 1);
        all[7].put_ext("p".chars().map(u32::from).collect(), 1);
        all[7].put_ext("P".chars().map(u32::from).collect(), 1);
        all[7].put_base("pm".chars().map(u32::from).collect(), 1);
        all[7].put_ext("pm".chars().map(u32::from).collect(), 1);
        all[7].put_ext("PM".chars().map(u32::from).collect(), 1);
        all[7].put_ext("Pm".chars().map(u32::from).collect(), 1);
        all[7].put_base("afternoon".chars().map(u32::from).collect(), 1);
        all[7].put_ext("afternoon".chars().map(u32::from).collect(), 1);
        all[7].put_ext("AFTERNOON".chars().map(u32::from).collect(), 1);
        all[7].put_ext("Afternoon".chars().map(u32::from).collect(), 1);
        all[7].put_base("nachmittag".chars().map(u32::from).collect(), 1);
        all[7].put_ext("nachmittag".chars().map(u32::from).collect(), 1);
        all[7].put_ext("NACHMITTAG".chars().map(u32::from).collect(), 1);
        all[7].put_ext("Nachmittag".chars().map(u32::from).collect(), 1);
        all[7].put_base("pomeriggio".chars().map(u32::from).collect(), 1);
        all[7].put_ext("pomeriggio".chars().map(u32::from).collect(), 1);
        all[7].put_ext("POMERIGGIO".chars().map(u32::from).collect(), 1);
        all[7].put_ext("Pomeriggio".chars().map(u32::from).collect(), 1);
        all[7].put_base("tarde".chars().map(u32::from).collect(), 1);
        all[7].put_ext("tarde".chars().map(u32::from).collect(), 1);
        all[7].put_ext("TARDE".chars().map(u32::from).collect(), 1);
        all[7].put_ext("Tarde".chars().map(u32::from).collect(), 1);
        all[7].put_base("middag".chars().map(u32::from).collect(), 1);
        all[7].put_ext("middag".chars().map(u32::from).collect(), 1);
        all[7].put_ext("MIDDAG".chars().map(u32::from).collect(), 1);
        all[7].put_ext("Middag".chars().map(u32::from).collect(), 1);
        all[7].put_base("eftermiddag".chars().map(u32::from).collect(), 1);
        all[7].put_ext("eftermiddag".chars().map(u32::from).collect(), 1);
        all[7].put_ext("EFTERMIDDAG".chars().map(u32::from).collect(), 1);
        all[7].put_ext("Eftermiddag".chars().map(u32::from).collect(), 1);
        all[7].put_base("popołudnie".chars().map(u32::from).collect(), 1);
        all[7].put_ext("popołudnie".chars().map(u32::from).collect(), 1);
        all[7].put_ext("POPOŁUDNIE".chars().map(u32::from).collect(), 1);
        all[7].put_ext("Popołudnie".chars().map(u32::from).collect(), 1);
        all[7].put_base("öğleden".chars().map(u32::from).collect(), 1);
        all[7].put_ext("öğleden".chars().map(u32::from).collect(), 1);
        all[7].put_ext("ÖĞLEDEN".chars().map(u32::from).collect(), 1);
        all[7].put_ext("Öğleden".chars().map(u32::from).collect(), 1);
        all[7].put_base("下午".chars().map(u32::from).collect(), 1);
        all[7].put_ext("下午".chars().map(u32::from).collect(), 1);
        all
    })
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
    fn every_owner_participates_in_cache_identity() {
        let mut owners = std::array::from_fn(|_| Namespace::default());
        let mut cache = VocabCache::default();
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
            let key = vec![97 + i as u32];
            assert_eq!(
                cache.classify(&owners, &key).unwrap().value(rule),
                missing(rule)
            );
            let old = owners[i].clone();
            owners[i].put_ext(key.clone(), 1);
            assert!(cache.classify(&owners, &key).is_none());
            cache.retain_matching(&owners);
            assert_eq!(cache.classify(&owners, &key).unwrap().value(rule), 1);
            owners[i] = old;
            cache.retain_matching(&owners);
            assert_eq!(
                cache.classify(&owners, &key).unwrap().value(rule),
                missing(rule)
            );
        }
    }

    #[test]
    fn edited_tables_mask_default_hits_without_building_prefix_indexes() {
        let mut owners = defaults().clone();
        let mut cache = VocabCache::default();
        let may: Token = "May".chars().map(u32::from).collect();
        owners[4].clear_recognition();
        owners[5].put_ext(may.clone(), 2);
        owners[0].put_ext(may.clone(), 0);
        let hit = cache.classify(&owners, &may).unwrap();
        assert_eq!(hit.value(Rule::Month), -1);
        assert_eq!(hit.value(Rule::Weekday), 2);
        assert_eq!(hit.value(Rule::Jump), 0);
        assert_eq!(namespace_value(&owners[5], Rule::Weekday, &may), 2);
        assert!(owners[5].index.0.get().is_none());
        owners[4] = defaults()[4].clone();
        cache.retain_matching(&owners);
        assert!(cache.classify(&owners, &may).is_none());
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
        assert_eq!((&simple).classify(&key).unwrap().value(Rule::Jump), 0);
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
