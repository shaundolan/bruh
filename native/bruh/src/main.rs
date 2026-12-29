// Native bootstrap runtime for bruh (queue 15).
//
// Runs .bru programs with no Python involved at runtime. Two execution
// tiers over one shared semantics core (see docs/native-spec.md, IR-1):
// the default AST-walking engine, and the bytecode stack-machine VM
// (--vm, IR-2) with VM-enforced execution budgets (--budget N). Both
// tiers must stay byte-identical to each other and to the Python
// oracle on the conformance fixtures (native/run_differential.py runs
// all three ways). Execution snapshots (IR-3) land in the VM tier:
// --snapshot-out PATH --snapshot-each N write deterministic JSONL
// machine-state records for replay/evidence.
//
// Semantics follow the Python reference implementation (the oracle):
//   - VR-1: tagged values, never shape-dispatched (VR-2). Maps are
//     insertion-ordered (key, value) pairs with string keys only.
//   - EX-1: truthiness matches the host: falsy is null, false, 0, 0.0,
//     "", [], {}.
//   - EX-2: errors carry a message and a line; a failure is never
//     swallowed - the process exits non-zero and prints
//     "Error: line N: <message>" like the host (BruhError stringifies
//     with its line prefix, and try/fallback's "err" binding gets the
//     same full text, matching str(BruhError)).
//   - EX-3: operands evaluate left to right, once each.
//   - EX-5: "==" is structural; numbers compare across int/float.
//   - Scopes are frames shared by Rc, so closures capture their
//     defining environment by reference exactly like the host's Env
//     chain; assignment walks frames innermost-first (set semantics),
//     let defines in the current frame only.
//   - Control flow: if/else (else if nests), while, for-in over a
//     list, break/continue guarded by loop depth, return guarded by
//     call depth, and jumps cannot escape a function boundary.
//   - Error lines follow the host parser's convention: every node
//     reports the line of its FIRST token (statement nodes: keyword
//     line; bin/un: operator line; index: '[' line; call: name line;
//     arity errors: the function's definition line).
//   - try/fallback binds "err" to the full error text (with line
//     prefix, matching str(BruhError)); break/continue/return
//     propagate through try.
//
// Known limits (recorded, not inherited - spec section 6):
//   - The 13 host builtins include describe and audit. Native
//     introspection covers the supported statement subset.
//   - range() with step 0: the host's Python range() raises an
//     uncaught ValueError (traceback, no "Error:" prefix); the native
//     engine reports a bruh error "range() step cannot be zero"
//     instead. Documented divergence; no fixture covers it.
//   - Containers are copied on assignment and argument passing, so
//     host pass-by-reference aliasing (mutating one list through two
//     names, or inside a function, and seeing it elsewhere) can
//     diverge.
//   - Float formatting (exponent notation) may diverge from the
//     host's repr.
//   - num() error text quotes its argument; strings containing both
//     quote styles render differently from Python's repr.
//   - use/agent/goal/intent/capability statements are not ported.
//   - VM tier (src/vm.rs): the instruction inventory follows the spec
//     contract, with one documented encoding deviation - a single
//     dynamically-typed IndexGet instead of the spec's typed
//     list-index/map-key split (the spec leaves the exact encoding to
//     queue 15; error text stays host-exact via shared read_index).
//     Tick/CheckCapability are reserved and never emitted; budgets are
//     instead a mandatory per-instruction dispatcher check (strictly
//     stronger). --budget is native-only: the AST engine and the host
//     have no budget, so budgeted runs intentionally diverge from the
//     oracle by erroring.
//   - VM tier known micro-divergence: a top-level "return <expr>"
//     evaluates the expression before reporting "'return' outside of
//     a function", where the AST engine errors first. No fixture
//     covers it; recorded, not inherited.
//   - Snapshots (IR-3) are VM-only, JSONL, one object per line: seq,
//     pc, instr, ticks, budget, stack, frames, calls, loops, traps,
//     grants. grants is reserved empty until capability statements
//     land (queue 17); closures record by name. Non-finite floats are
//     quoted strings (JSON has no NaN/Infinity). A v2 end record
//     includes the final visible state, output, and any runtime error.
//     Write and flush failures fail the run.

use std::cell::RefCell;
use std::env;
use std::fs;
use std::io::BufWriter;
use std::path::{Path, PathBuf};
use std::process::exit;
use std::rc::Rc;

mod bigint;
mod vm;
mod agent;

use bigint::Big;

// ---------------------------------------------------------------------------
// Values (VR-1)
// ---------------------------------------------------------------------------

// A scope frame, shared by Rc so closures capture live environments.
type Frame = Rc<RefCell<Vec<(String, Value)>>>;

#[derive(Clone, Debug)]
struct FnDef {
    name: String,
    params: Vec<String>,
    body: Vec<Stmt>,
    // The defining frames, captured by reference (Rc handles clone).
    captured: Vec<Frame>,
    // The 'fn' keyword's line; arity errors report here (host fn.line).
    line: usize,
    // Bytecode for the VM tier (IR-1/IR-2, docs/native-spec.md). The
    // AST engine never populates it; the VM compiler does, and only
    // the VM executes it.
    vcode: Option<Rc<vm::FnCode>>,
}

#[derive(Clone, Debug)]
enum Value {
    Null,
    Bool(bool),
    Int(Big),
    Float(f64),
    Str(String),
    List(Vec<Value>),
    Map(Vec<(String, Value)>), // insertion order preserved (VR-3a)
    Fn(Rc<FnDef>),
}

fn type_name(v: &Value) -> &'static str {
    // Python type names, matching the host's type(value).__name__
    // in len()'s error text.
    match v {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Int(_) => "int",
        Value::Float(_) => "float",
        Value::Str(_) => "str",
        Value::List(_) => "list",
        Value::Map(_) => "dict",
        Value::Fn(_) => "BruhFunction",
    }
}

fn as_number(v: &Value) -> Option<f64> {
    match v {
        Value::Int(i) => Some(i.to_f64()),
        Value::Float(f) => Some(*f),
        _ => None,
    }
}

fn is_number(v: &Value) -> bool {
    matches!(v, Value::Int(_) | Value::Float(_))
}

// Comparison-only numeric view: the host's ordering gates use
// isinstance(x, (int, float)), and Python bools ARE ints, so true/false
// participate in ordering and cross-type equality. Arithmetic gates keep
// rejecting bools (the host rejects them explicitly), so this helper is
// deliberately NOT used by the arithmetic paths.
fn cmp_number(v: &Value) -> Option<f64> {
    match v {
        Value::Int(i) => Some(i.to_f64()),
        Value::Float(f) => Some(*f),
        Value::Bool(b) => Some(if *b { 1.0 } else { 0.0 }),
        _ => None,
    }
}

// EX-1: falsy is exactly null, false, 0, 0.0, "", [], {}.
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Int(i) => !i.is_zero(),
        Value::Float(f) => *f != 0.0,
        Value::Str(s) => !s.is_empty(),
        Value::List(l) => !l.is_empty(),
        Value::Map(m) => !m.is_empty(),
        Value::Fn(_) => true,
    }
}

// stringify mirrors the host's Interpreter.stringify:
// null/true/false, integral floats as integers, lists "[a, b]",
// maps "{k: v}" in insertion order, functions "<fn name>",
// bare strings.
fn stringify(v: &Value) -> String {
    match v {
        Value::Null => "null".to_string(),
        Value::Bool(b) => if *b { "true" } else { "false" }.to_string(),
        Value::Int(i) => format!("{}", i),
        Value::Float(f) => {
            if f.is_nan() {
                "nan".to_string()
            } else if f.is_infinite() {
                format!("{}", f) // Rust Display already yields "inf"/"-inf"
            } else if f.fract() == 0.0 && f.abs() < 9.2e18 {
                format!("{}", *f as i64)
            } else {
                py_float_str(*f)
            }
        }
        Value::Str(s) => s.clone(),
        Value::List(items) => {
            let parts: Vec<String> = items.iter().map(stringify).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Map(pairs) => {
            let parts: Vec<String> = pairs
                .iter()
                .map(|(k, val)| format!("{}: {}", k, stringify(val)))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
        Value::Fn(f) => format!("<fn {}>", f.name),
    }
}

// Python-style float rendering for non-integral floats: shortest
// round-trip digits, scientific notation when the decimal exponent is
// below -4 (1e-10, 1.5e-08), fixed notation otherwise (0.0001).
// Hand-rolled: the crate stays dependency-free.
fn py_float_str(f: f64) -> String {
    let sign = if f < 0.0 { "-" } else { "" };
    let e = format!("{:e}", f.abs());
    let (mant, exp) = e.split_once('e').expect("exponent format");
    let exp: i32 = exp.parse().expect("exponent digits");
    let digits: String = mant.chars().filter(|c| *c != '.').collect();
    if exp < -4 {
        let mut out = String::new();
        out.push_str(&digits[..1]);
        if digits.len() > 1 {
            out.push('.');
            out.push_str(&digits[1..]);
        }
        out.push_str(&format!(
            "e{}{:02}",
            if exp < 0 { "-" } else { "+" },
            exp.abs()
        ));
        format!("{}{}", sign, out)
    } else {
        // Rust Display is fixed-notation shortest-round-trip here, which
        // matches Python's fixed-notation repr for exponents >= -4.
        format!("{}{}", sign, format!("{}", f.abs()))
    }
}

// EX-5: structural equality. Numbers compare across int/float.
// Functions compare by identity, like the host's object equality.
fn eq_values(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Null, Value::Null) => true,
        (Value::Bool(x), Value::Bool(y)) => x == y,
        // Exact big-int equality before the f64 comparison guard, so two
        // integers that differ beyond f64 precision stay distinct.
        (Value::Int(x), Value::Int(y)) => x == y,
        // The host compares with raw Python equality, where bool is an
        // int subclass: true == 1 and false == 0.0 hold host-side.
        (x, y) if cmp_number(x).is_some() && cmp_number(y).is_some() => {
            let (xf, yf) = (cmp_number(x).unwrap(), cmp_number(y).unwrap());
            xf == yf
        }
        (Value::Str(x), Value::Str(y)) => x == y,
        (Value::List(xs), Value::List(ys)) => {
            xs.len() == ys.len() && xs.iter().zip(ys.iter()).all(|(p, q)| eq_values(p, q))
        }
        (Value::Map(xs), Value::Map(ys)) => {
            if xs.len() != ys.len() {
                return false;
            }
            // Insertion-order-insensitive structural equality on keys.
            xs.iter().all(|(k, v)| {
                ys.iter()
                    .find(|(k2, _)| k2 == k)
                    .map(|(_, v2)| eq_values(v, v2))
                    .unwrap_or(false)
            })
        }
        (Value::Fn(a), Value::Fn(b)) => Rc::ptr_eq(a, b),
        _ => false,
    }
}

// Indexing semantics and error text mirror the host's _read_index /
// _write_index exactly, including negative-index adjustment (the
// error reports the ADJUSTED index) and single-character string
// indexing.
fn read_index(obj: &Value, idx: &Value) -> Result<Value, String> {
    match obj {
        Value::Map(pairs) => {
            let k = match idx {
                Value::Str(s) => s,
                other => return Err(format!("map keys must be strings, got {}", stringify(other))),
            };
            pairs
                .iter()
                .find(|(key, _)| key == k)
                .map(|(_, v)| v.clone())
                .ok_or_else(|| format!("no key '{}' in map", k))
        }
        Value::List(items) => {
            let n = match idx {
                Value::Int(i) => match i.to_i64() {
                    Some(n) => n,
                    None => {
                        return Err(format!(
                            "index {} out of range (length {})",
                            i,
                            items.len()
                        ))
                    }
                },
                other => return Err(format!("index must be an integer, got {}", stringify(other))),
            };
            let mut i = n;
            if i < 0 {
                i += items.len() as i64;
            }
            if i >= 0 && (i as usize) < items.len() {
                Ok(items[i as usize].clone())
            } else {
                Err(format!("index {} out of range (length {})", i, items.len()))
            }
        }
        Value::Str(s) => {
            let n = match idx {
                Value::Int(i) => match i.to_i64() {
                    Some(n) => n,
                    None => {
                        return Err(format!(
                            "index {} out of range (length {})",
                            i,
                            s.chars().count()
                        ))
                    }
                },
                other => return Err(format!("index must be an integer, got {}", stringify(other))),
            };
            let chars: Vec<char> = s.chars().collect();
            let mut i = n;
            if i < 0 {
                i += chars.len() as i64;
            }
            if i >= 0 && (i as usize) < chars.len() {
                Ok(Value::Str(chars[i as usize].to_string()))
            } else {
                Err(format!("index {} out of range (length {})", i, chars.len()))
            }
        }
        other => Err(format!("cannot index into {}", stringify(other))),
    }
}

// Both native tiers evaluate every literal value in source order.
// A repeated key replaces the value at its first insertion position.
fn map_literal(pairs: impl IntoIterator<Item = (String, Value)>) -> Value {
    let mut out = Vec::new();
    let mut positions = std::collections::HashMap::new();
    for (key, value) in pairs {
        let i = *positions.entry(key.clone()).or_insert(out.len());
        if i == out.len() {
            out.push((key, value));
        } else {
            out[i].1 = value;
        }
    }
    Value::Map(out)
}

// Retain the root and its siblings when assigning through multiple
// indices. The caller commits this copy only after the full write succeeds.
fn write_path(root: &mut Value, indices: &[Value], value: Value) -> Result<(), String> {
    let (last, parents) = indices.split_last().ok_or("missing assignment index")?;
    let mut target = root;
    for (pos, idx) in parents.iter().enumerate() {
        target = match (target, idx) {
            (Value::Map(pairs), Value::Str(k)) => pairs.iter_mut()
                .find(|(key, _)| key == k)
                .map(|(_, v)| v)
                .ok_or_else(|| format!("no key '{}' in map", k))?,
            (Value::List(items), Value::Int(n)) => {
                let len = items.len();
                let raw = n.to_i64().ok_or_else(|| {
                    format!("index {} out of range (length {})", n, len)
                })?;
                let i = if raw < 0 { raw + len as i64 } else { raw };
                items.get_mut(i as usize)
                    .ok_or_else(|| format!("index {} out of range (length {})", i, len))?
            }
            // Reuse the read diagnostics for non-containers and bad keys.
            (other, index) => {
                let mut child = read_index(other, index)?;
                for next in &parents[pos + 1..] {
                    child = read_index(&child, next)?;
                }
                return write_index(&mut child, last, value);
            }
        };
    }
    write_index(target, last, value)
}

fn write_index(obj: &mut Value, idx: &Value, value: Value) -> Result<(), String> {
    match obj {
        Value::Map(pairs) => {
            let k = match idx {
                Value::Str(s) => s.clone(),
                other => return Err(format!("map keys must be strings, got {}", stringify(other))),
            };
            if let Some(slot) = pairs.iter_mut().find(|(key, _)| *key == k) {
                slot.1 = value;
            } else {
                pairs.push((k, value));
            }
            Ok(())
        }
        Value::List(items) => {
            let n = match idx {
                Value::Int(i) => match i.to_i64() {
                    Some(n) => n,
                    None => {
                        return Err(format!(
                            "index {} out of range (length {})",
                            i,
                            items.len()
                        ))
                    }
                },
                other => return Err(format!("index must be an integer, got {}", stringify(other))),
            };
            let mut i = n;
            if i < 0 {
                i += items.len() as i64;
            }
            if i >= 0 && (i as usize) < items.len() {
                items[i as usize] = value;
                Ok(())
            } else {
                Err(format!("index {} out of range (length {})", i, items.len()))
            }
        }
        // The host allows string indexing for reads only; assignment
        // into a string falls through to the generic failure.
        other => Err(format!("cannot assign index into {}", stringify(other))),
    }
}

// ---------------------------------------------------------------------------
// Lexer
// ---------------------------------------------------------------------------

#[derive(Clone, Debug, PartialEq)]
enum Tok {
    Num(f64, Option<Big>), // f64 value; exact integer when Some
    Str(String),
    Name(String),
    Kw(String),
    Op(String),
    LParen,
    RParen,
    LBracket,
    RBracket,
    LBrace,
    RBrace,
    Comma,
    Colon,
    Newline,
    Eof,
}

const KEYWORDS: &[&str] = &[
    "let", "fn", "agent", "goal", "intent", "capability", "try", "fallback", "if", "else",
    "while", "for", "in", "return", "break", "continue", "use", "and", "or", "not", "true",
    "false", "null",
];

fn tokenize(src: &str) -> Result<Vec<Tok>, String> {
    let chars: Vec<char> = src.chars().collect();
    let mut i = 0usize;
    let mut line = 1usize;
    let mut out: Vec<Tok> = Vec::new();
    while i < chars.len() {
        let c = chars[i];
        if c == '\n' {
            out.push(Tok::Newline);
            line += 1;
            i += 1;
            continue;
        }
        if c == ' ' || c == '\r' || c == '\t' {
            i += 1;
            continue;
        }
        if c == '#' {
            while i < chars.len() && chars[i] != '\n' {
                i += 1;
            }
            continue;
        }
        if c.is_ascii_digit() {
            let start = i;
            let mut is_float = false;
            while i < chars.len() && (chars[i].is_ascii_digit() || chars[i] == '.') {
                if chars[i] == '.' {
                    if is_float {
                        return Err(format!("line {}: bad number", line));
                    }
                    is_float = true;
                }
                i += 1;
            }
            let text: String = chars[start..i].iter().collect();
            let val: f64 = text
                .parse()
                .map_err(|_| format!("line {}: bad number {}", line, text))?;
            // Integers keep their exact value alongside the f64 view; the
            // host never loses precision here (docs/native-spec.md 1.1).
            let exact = if !is_float {
                match Big::from_str(&text) {
                    Some(b) => Some(b),
                    None => return Err(format!("line {}: bad number {}", line, text)),
                }
            } else {
                None
            };
            out.push(Tok::Num(val, exact));
            continue;
        }
        if c.is_alphabetic() || c == '_' {
            let start = i;
            while i < chars.len() && (chars[i].is_alphanumeric() || chars[i] == '_') {
                i += 1;
            }
            let word: String = chars[start..i].iter().collect();
            if KEYWORDS.contains(&word.as_str()) {
                out.push(Tok::Kw(word));
            } else {
                out.push(Tok::Name(word));
            }
            continue;
        }
        if c == '"' {
            i += 1;
            let mut s = String::new();
            loop {
                if i >= chars.len() {
                    return Err(format!("line {}: unterminated string", line));
                }
                let ch = chars[i];
                if ch == '"' {
                    i += 1;
                    break;
                }
                if ch == '\\' && i + 1 < chars.len() {
                    i += 1;
                    let esc = chars[i];
                    match esc {
                        'n' => s.push('\n'),
                        't' => s.push('\t'),
                        'r' => s.push('\r'),
                        other => s.push(other),
                    }
                    i += 1;
                    continue;
                }
                if ch == '\n' {
                    return Err(format!("line {}: unterminated string", line));
                }
                s.push(ch);
                i += 1;
            }
            out.push(Tok::Str(s));
            continue;
        }
        let two: String = if i + 1 < chars.len() {
            chars[i..i + 2].iter().collect()
        } else {
            String::new()
        };
        if two == "==" || two == "!=" || two == "<=" || two == ">=" {
            out.push(Tok::Op(two));
            i += 2;
            continue;
        }
        match c {
            '(' => { out.push(Tok::LParen); i += 1; }
            ')' => { out.push(Tok::RParen); i += 1; }
            '[' => { out.push(Tok::LBracket); i += 1; }
            ']' => { out.push(Tok::RBracket); i += 1; }
            '{' => { out.push(Tok::LBrace); i += 1; }
            '}' => { out.push(Tok::RBrace); i += 1; }
            ',' => { out.push(Tok::Comma); i += 1; }
            ':' => { out.push(Tok::Colon); i += 1; }
            '+' | '-' | '*' | '/' | '%' | '<' | '>' | '=' => {
                out.push(Tok::Op(c.to_string()));
                i += 1;
            }
            other => return Err(format!("line {}: unexpected character {:?}", line, other)),
        }
    }
    out.push(Tok::Eof);
    Ok(out)
}

// ---------------------------------------------------------------------------
// AST
// ---------------------------------------------------------------------------

#[derive(Clone, Debug)]
enum Expr {
    Num(f64, Option<Big>),
    Str(String),
    Bool(bool),
    Null,
    Var(String, usize),
    List(Vec<Expr>),
    Map(Vec<(String, Expr)>),
    Un(String, Box<Expr>, usize),
    Bin(String, Box<Expr>, Box<Expr>, usize),
    Index(Box<Expr>, Box<Expr>, usize),
    Call(String, Vec<Expr>, usize),
}
// Line fields (where present) carry the line of the node's FIRST
// token, the host parser's convention; only nodes that can raise
// runtime errors carry one.

#[derive(Clone, Debug)]
enum Fallback {
    Block(Vec<Stmt>),
    Expr(Expr),
}

#[derive(Clone, Debug)]
enum Stmt {
    Let(String, Expr),
    Assign(String, Expr, usize),
    AssignIndex(String, Vec<Expr>, Expr, usize),
    If(Expr, Vec<Stmt>, Option<Vec<Stmt>>),
    While(Expr, Vec<Stmt>),
    For(String, Expr, Vec<Stmt>, usize),
    Fn(String, Vec<String>, Vec<Stmt>, usize),
    Return(Option<Expr>, usize),
    Break(usize),
    Continue(usize),
    Try(Vec<Stmt>, Fallback),
    // Queue 17 inc 3: native parsing of the host's agent-state statements
    // (interpreter.py exec_agent/exec_goal/exec_intent/exec_capability,
    // 370-400). Capability is always denied natively (AU-1).
    Agent(String, Vec<Stmt>, usize),
    Goal(String, Vec<Stmt>, usize),
    Intent(String, usize),
    Capability(String, usize),
    // use: host mirror (parser.py parse_use, interpreter.py exec_use).
    // Carries the literal path and the line of the use keyword.
    Use(String, usize),
    Expr(Expr),
}

// Control-flow signals. Err is the only channel try/fallback catches;
// Break/Continue/Return propagate through try, exactly like the
// host's exception classes. Break/Continue carry the signal's line
// so an escape error reports the jump statement (host sig.line).
#[derive(Debug)]
enum Ctrl {
    Normal,
    Break(usize),
    Continue(usize),
    Return(Value),
}

// ---------------------------------------------------------------------------
// Parser (recursive descent, same precedence chain as the host)
// ---------------------------------------------------------------------------

struct Parser {
    toks: Vec<Tok>,
    pos: usize,
}

type PErr = String;

impl Parser {
    fn new(toks: Vec<Tok>) -> Self {
        Parser { toks, pos: 0 }
    }

    fn peek(&self) -> &Tok {
        &self.toks[self.pos]
    }

    fn peek_at(&self, offset: usize) -> &Tok {
        let idx = (self.pos + offset).min(self.toks.len() - 1);
        &self.toks[idx]
    }

    fn line(&self) -> usize {
        // Lines are tracked implicitly by counting newlines consumed so far.
        1 + self.toks[..self.pos].iter().filter(|t| **t == Tok::Newline).count()
    }

    fn advance(&mut self) -> Tok {
        let t = self.toks[self.pos].clone();
        if self.pos + 1 < self.toks.len() {
            self.pos += 1;
        }
        t
    }

    fn skip_newlines(&mut self) {
        while *self.peek() == Tok::Newline {
            self.pos += 1;
        }
    }

    fn at_op(&self, op: &str) -> bool {
        matches!(self.peek(), Tok::Op(o) if o == op)
    }

    fn at_kw(&self, kw: &str) -> bool {
        matches!(self.peek(), Tok::Kw(k) if k == kw)
    }

    fn expect_name(&mut self, after: &str) -> Result<String, PErr> {
        match self.advance() {
            Tok::Name(n) => Ok(n),
            other => Err(format!(
                "line {}: expected name after {}, got {:?}",
                self.line(),
                after,
                other
            )),
        }
    }

    // String literal after a keyword (goal/intent names are strings,
    // host parser.py 141-155). Parse-error wording follows the native
    // style; only runtime behavior is held to byte parity.
    fn expect_string(&mut self, after: &str) -> Result<String, PErr> {
        match self.advance() {
            Tok::Str(s) => Ok(s),
            other => Err(format!(
                "line {}: expected string after {}, got {:?}",
                self.line(),
                after,
                other
            )),
        }
    }

    fn expect_op(&mut self, op: &str) -> Result<(), PErr> {
        let ok = match op {
            "(" => matches!(self.peek(), Tok::LParen),
            ")" => matches!(self.peek(), Tok::RParen),
            "[" => matches!(self.peek(), Tok::LBracket),
            "]" => matches!(self.peek(), Tok::RBracket),
            "{" => matches!(self.peek(), Tok::LBrace),
            "}" => matches!(self.peek(), Tok::RBrace),
            ":" => matches!(self.peek(), Tok::Colon),
            o => matches!(self.peek(), Tok::Op(x) if x == o),
        };
        if ok {
            self.advance();
            Ok(())
        } else {
            Err(format!("line {}: expected {:?}", self.line(), op))
        }
    }

    fn parse_program(&mut self) -> Result<Vec<Stmt>, PErr> {
        let mut stmts = Vec::new();
        loop {
            self.skip_newlines();
            if *self.peek() == Tok::Eof {
                break;
            }
            stmts.push(self.parse_statement()?);
        }
        Ok(stmts)
    }

    fn parse_statement(&mut self) -> Result<Stmt, PErr> {
        if self.at_kw("let") {
            self.advance();
            let name = self.expect_name("let")?;
            self.expect_op("=")?;
            let expr = self.parse_expression()?;
            return Ok(Stmt::Let(name, expr));
        }
        if self.at_kw("try") {
            self.advance();
            let body = self.parse_block()?;
            self.skip_newlines();
            let fallback = if self.at_kw("fallback") {
                self.advance();
                if *self.peek() == Tok::LBrace {
                    Fallback::Block(self.parse_block()?)
                } else {
                    Fallback::Expr(self.parse_expression()?)
                }
            } else {
                Fallback::Block(Vec::new())
            };
            return Ok(Stmt::Try(body, fallback));
        }
        if self.at_kw("fn") {
            let ln = self.line();
            self.advance();
            let name = self.expect_name("fn")?;
            self.expect_op("(")?;
            let mut params = Vec::new();
            if *self.peek() != Tok::RParen {
                loop {
                    params.push(self.expect_name("fn parameter")?);
                    if *self.peek() == Tok::Comma {
                        self.advance();
                        continue;
                    }
                    break;
                }
            }
            self.expect_op(")")?;
            let body = self.parse_block()?;
            return Ok(Stmt::Fn(name, params, body, ln));
        }
        if self.at_kw("agent") {
            let ln = self.line();
            self.advance();
            let name = self.expect_name("agent")?;
            let body = self.parse_block()?;
            return Ok(Stmt::Agent(name, body, ln));
        }
        if self.at_kw("goal") {
            let ln = self.line();
            self.advance();
            let name = self.expect_string("goal")?;
            let body = self.parse_block()?;
            return Ok(Stmt::Goal(name, body, ln));
        }
        if self.at_kw("intent") {
            let ln = self.line();
            self.advance();
            let text = self.expect_string("intent")?;
            return Ok(Stmt::Intent(text, ln));
        }
        if self.at_kw("capability") {
            let ln = self.line();
            self.advance();
            let name = self.expect_name("capability")?;
            return Ok(Stmt::Capability(name, ln));
        }
        if self.at_kw("if") {
            return self.parse_if();
        }
        if self.at_kw("while") {
            self.advance();
            let cond = self.parse_expression()?;
            let body = self.parse_block()?;
            return Ok(Stmt::While(cond, body));
        }
        if self.at_kw("for") {
            let ln = self.line();
            self.advance();
            let name = self.expect_name("for")?;
            if !self.at_kw("in") {
                return Err(format!("line {}: expected 'in' after for variable", self.line()));
            }
            self.advance();
            let iter = self.parse_expression()?;
            let body = self.parse_block()?;
            return Ok(Stmt::For(name, iter, body, ln));
        }
        if self.at_kw("return") {
            let ln = self.line();
            self.advance();
            let expr = if *self.peek() == Tok::Newline
                || *self.peek() == Tok::RBrace
                || *self.peek() == Tok::Eof
            {
                None
            } else {
                Some(self.parse_expression()?)
            };
            return Ok(Stmt::Return(expr, ln));
        }
        if self.at_kw("break") {
            let ln = self.line();
            self.advance();
            return Ok(Stmt::Break(ln));
        }
        if self.at_kw("continue") {
            let ln = self.line();
            self.advance();
            return Ok(Stmt::Continue(ln));
        }
        // use: a string literal path, relative to the importing file's
        // directory at runtime (host parser.py parse_use).
        if self.at_kw("use") {
            let ln = self.line();
            self.advance();
            let path = self.expect_string("use")?;
            return Ok(Stmt::Use(path, ln));
        }
        if self.at_kw("agent")
            || self.at_kw("goal")
            || self.at_kw("intent")
            || self.at_kw("capability")
        {
            return Err(format!(
                "line {}: the '{}' statement is not in the queue-15 bootstrap subset yet",
                self.line(),
                self.peek_line_kw()
            ));
        }
        // Assignment statement: NAME followed by '=' or '[' (not '==',
        // which the lexer emits as one token). Indexed targets collect
        // '[ expr ]' groups, then '=' and the value expression.
        if let Tok::Name(n) = self.peek().clone() {
            match self.peek_at(1).clone() {
                Tok::Op(op) if op == "=" => {
                    let ln = self.line();
                    self.advance();
                    self.advance();
                    let expr = self.parse_expression()?;
                    return Ok(Stmt::Assign(n, expr, ln));
                }
                Tok::LBracket => {
                    let ln = self.line();
                    self.advance(); // the NAME
                    let mut idxs: Vec<Expr> = Vec::new();
                    while *self.peek() == Tok::LBracket {
                        self.advance();
                        idxs.push(self.parse_expression()?);
                        self.expect_op("]")?;
                    }
                    self.expect_op("=")?;
                    let value = self.parse_expression()?;
                    return Ok(Stmt::AssignIndex(n, idxs, value, ln));
                }
                _ => {}
            }
        }
        let expr = self.parse_expression()?;
        Ok(Stmt::Expr(expr))
    }

    fn peek_line_kw(&self) -> String {
        match self.peek() {
            Tok::Kw(k) => k.clone(),
            _ => String::from("?"),
        }
    }

    // 'else if' nests: the nested if becomes a one-statement block,
    // exactly like the host parser.
    fn parse_if(&mut self) -> Result<Stmt, PErr> {
        self.advance(); // 'if'
        let cond = self.parse_expression()?;
        let then_body = self.parse_block()?;
        self.skip_newlines();
        let mut else_body = None;
        if self.at_kw("else") {
            self.advance();
            if self.at_kw("if") {
                else_body = Some(vec![self.parse_if()?]);
            } else {
                else_body = Some(self.parse_block()?);
            }
        }
        Ok(Stmt::If(cond, then_body, else_body))
    }

    fn parse_block(&mut self) -> Result<Vec<Stmt>, PErr> {
        self.skip_newlines();
        self.expect_op("{")?;
        let mut stmts = Vec::new();
        loop {
            self.skip_newlines();
            if *self.peek() == Tok::RBrace {
                self.advance();
                break;
            }
            if *self.peek() == Tok::Eof {
                return Err(format!("line {}: expected '}}' to close block", self.line()));
            }
            stmts.push(self.parse_statement()?);
        }
        Ok(stmts)
    }

    fn parse_expression(&mut self) -> Result<Expr, PErr> {
        self.parse_or()
    }

    fn parse_or(&mut self) -> Result<Expr, PErr> {
        let mut left = self.parse_and()?;
        while self.at_kw("or") {
            let ln = self.line();
            self.advance();
            let right = self.parse_and()?;
            left = Expr::Bin("or".into(), Box::new(left), Box::new(right), ln);
        }
        Ok(left)
    }

    fn parse_and(&mut self) -> Result<Expr, PErr> {
        let mut left = self.parse_not()?;
        while self.at_kw("and") {
            let ln = self.line();
            self.advance();
            let right = self.parse_not()?;
            left = Expr::Bin("and".into(), Box::new(left), Box::new(right), ln);
        }
        Ok(left)
    }

    fn parse_not(&mut self) -> Result<Expr, PErr> {
        if self.at_kw("not") {
            let ln = self.line();
            self.advance();
            let inner = self.parse_not()?;
            return Ok(Expr::Un("not".into(), Box::new(inner), ln));
        }
        self.parse_compare()
    }

    fn parse_compare(&mut self) -> Result<Expr, PErr> {
        let mut left = self.parse_add()?;
        loop {
            let op = match self.peek() {
                Tok::Op(o) if o == "==" || o == "!=" || o == "<" || o == "<=" || o == ">" || o == ">=" => o.clone(),
                _ => break,
            };
            let ln = self.line();
            self.advance();
            let right = self.parse_add()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right), ln);
        }
        Ok(left)
    }

    fn parse_add(&mut self) -> Result<Expr, PErr> {
        let mut left = self.parse_mul()?;
        loop {
            let op = match self.peek() {
                Tok::Op(o) if o == "+" || o == "-" => o.clone(),
                _ => break,
            };
            let ln = self.line();
            self.advance();
            let right = self.parse_mul()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right), ln);
        }
        Ok(left)
    }

    fn parse_mul(&mut self) -> Result<Expr, PErr> {
        let mut left = self.parse_unary()?;
        loop {
            let op = match self.peek() {
                Tok::Op(o) if o == "*" || o == "/" || o == "%" => o.clone(),
                _ => break,
            };
            let ln = self.line();
            self.advance();
            let right = self.parse_unary()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right), ln);
        }
        Ok(left)
    }

    fn parse_unary(&mut self) -> Result<Expr, PErr> {
        if self.at_op("-") {
            let ln = self.line();
            self.advance();
            let inner = self.parse_unary()?;
            return Ok(Expr::Un("-".into(), Box::new(inner), ln));
        }
        self.parse_postfix()
    }

    fn parse_postfix(&mut self) -> Result<Expr, PErr> {
        let mut node = self.parse_atom()?;
        loop {
            if *self.peek() == Tok::LBracket {
                let ln = self.line();
                self.advance();
                self.skip_newlines();
                let idx = self.parse_expression()?;
                self.skip_newlines();
                self.expect_op("]")?;
                node = Expr::Index(Box::new(node), Box::new(idx), ln);
            } else {
                break;
            }
        }
        Ok(node)
    }

    fn parse_atom(&mut self) -> Result<Expr, PErr> {
        match self.peek().clone() {
            Tok::Num(v, exact) => {
                self.advance();
                Ok(Expr::Num(v, exact))
            }
            Tok::Str(s) => {
                self.advance();
                Ok(Expr::Str(s))
            }
            Tok::Kw(k) if k == "true" || k == "false" => {
                self.advance();
                Ok(Expr::Bool(k == "true"))
            }
            Tok::Kw(k) if k == "null" => {
                self.advance();
                Ok(Expr::Null)
            }
            Tok::Name(n) => {
                let ln = self.line();
                self.advance();
                if *self.peek() == Tok::LParen {
                    self.advance();
                    let mut args = Vec::new();
                    loop {
                        self.skip_newlines();
                        if *self.peek() == Tok::RParen {
                            self.advance();
                            break;
                        }
                        args.push(self.parse_expression()?);
                        self.skip_newlines();
                        if *self.peek() == Tok::Comma {
                            self.advance();
                            continue;
                        }
                        self.skip_newlines();
                        if *self.peek() == Tok::RParen {
                            self.advance();
                            break;
                        }
                        return Err(format!("line {}: expected ',' or ')' in call to {}", self.line(), n));
                    }
                    Ok(Expr::Call(n, args, ln))
                } else {
                    Ok(Expr::Var(n, ln))
                }
            }
            Tok::LParen => {
                self.advance();
                self.skip_newlines();
                let inner = self.parse_expression()?;
                self.skip_newlines();
                self.expect_op(")")?;
                Ok(inner)
            }
            Tok::LBracket => {
                self.advance();
                let mut items = Vec::new();
                loop {
                    self.skip_newlines();
                    if *self.peek() == Tok::RBracket {
                        self.advance();
                        break;
                    }
                    items.push(self.parse_expression()?);
                    self.skip_newlines();
                    if *self.peek() == Tok::Comma {
                        self.advance();
                        continue;
                    }
                    self.skip_newlines();
                    if *self.peek() == Tok::RBracket {
                        self.advance();
                        break;
                    }
                    return Err(format!("line {}: expected ',' or ']' in list", self.line()));
                }
                Ok(Expr::List(items))
            }
            Tok::LBrace => {
                self.advance();
                let mut pairs = Vec::new();
                loop {
                    self.skip_newlines();
                    if *self.peek() == Tok::RBrace {
                        self.advance();
                        break;
                    }
                    // The host accepts both string tokens and bare names
                    // as map keys.
                    let key = match self.advance() {
                        Tok::Str(s) => s,
                        Tok::Name(n) => n,
                        other => {
                            return Err(format!(
                                "line {}: map key must be a string, got {:?}",
                                self.line(),
                                other
                            ))
                        }
                    };
                    self.skip_newlines();
                    self.expect_op(":")?;
                    self.skip_newlines();
                    let val = self.parse_expression()?;
                    pairs.push((key, val));
                    self.skip_newlines();
                    if *self.peek() == Tok::Comma {
                        self.advance();
                        continue;
                    }
                    self.skip_newlines();
                    if *self.peek() == Tok::RBrace {
                        self.advance();
                        break;
                    }
                    return Err(format!("line {}: expected ',' or '}}' in map", self.line()));
                }
                Ok(Expr::Map(pairs))
            }
            other => Err(format!("line {}: unexpected {:?} in expression", self.line(), other)),
        }
    }
}

// ---------------------------------------------------------------------------
// Evaluator (tree-walking; scopes are shared frames, closures by Rc)
// ---------------------------------------------------------------------------

#[derive(Debug)]
struct RuntimeError {
    msg: String,
    line: usize,
    // raw=true means msg already carries its own "line N: " prefix
    // (lexer/parser errors propagated out of a `use`d file must not be
    // re-prefixed; the host propagates imported-file parse errors
    // unwrapped, with the imported file's own line numbers).
    raw: bool,
}

impl RuntimeError {
    fn new(msg: impl Into<String>, line: usize) -> Self {
        RuntimeError { msg: msg.into(), line, raw: false }
    }

    // For errors whose text is already fully prefixed ("line N: msg").
    fn raw(msg: impl Into<String>) -> Self {
        RuntimeError { msg: msg.into(), line: 0, raw: true }
    }
}

// The host's BruhError str includes the line prefix ("line N: msg"),
// so all top-level error printing goes through Display. Raw errors
// (imported-file parse errors) print as-is.
impl std::fmt::Display for RuntimeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        if self.raw {
            write!(f, "{}", self.msg)
        } else {
            write!(f, "line {}: {}", self.line, self.msg)
        }
    }
}

// Queue 17 inc 3: host agent state (interpreter.py 97-115, 370-400),
// shared by the AST engine and the VM. Queue 17 inc 4: the granted-
// capabilities list lives on the VM (cap_available/cap_granted, the
// embedder-supplied --grant registry); this struct keeps only the
// registry-free host state. The AST tier's registry stays empty (AU-1),
// so every capability statement on that path denies, exactly like the
// host's default registry before any grant.
#[derive(Default)]
struct AgentState {
    agents: Vec<String>,
    intents: Vec<String>,
    // Goals registered by name, replace-by-name like the host's goals
    // dict (interpreter.py 378-382). Stored but not runnable natively:
    // run_goal is a host-only entry point (repl.py/runner.py).
    goals: Vec<(String, Rc<FnDef>)>,
    audit_log: Vec<Value>,
}

impl AgentState {
    fn register_agent(&mut self, name: &str) {
        if !self.agents.iter().any(|n| n == name) {
            self.agents.push(name.to_string());
        }
    }

    fn register_intent(&mut self, text: &str) {
        if !self.intents.iter().any(|t| t == text) {
            self.intents.push(text.to_string());
        }
    }

    fn register_goal(&mut self, name: String, f: Rc<FnDef>) {
        // Replace-by-name keeps the original insertion slot, like a
        // Python dict assignment to an existing key.
        match self.goals.iter().position(|(n, _)| *n == name) {
            Some(i) => self.goals[i].1 = f,
            None => self.goals.push((name, f)),
        }
    }

    fn goal_names(&self) -> Vec<String> {
        // describe() reports goals sorted (interpreter.py describe).
        let mut names: Vec<String> = self.goals.iter().map(|(n, _)| n.clone()).collect();
        names.sort();
        names
    }

    fn audit_entry(&mut self, event: &str, name: &str, line: usize) {
        // Host _audit dict key order (interpreter.py 135-143): event,
        // name, line. Insertion order is preserved for stringify().
        self.audit_log.push(Value::Map(vec![
            ("event".to_string(), Value::Str(event.to_string())),
            ("name".to_string(), Value::Str(name.to_string())),
            ("line".to_string(), Value::Int(Big::from_i64(line as i64))),
        ]));
    }
}

// Python str repr for the capability-denial message. Names come from
// NAME tokens (identifiers), so the common case is always single
// quotes; the fallbacks cover strings containing quotes.
fn py_repr(s: &str) -> String {
    if !s.contains('\'') {
        format!("'{}'", s)
    } else if !s.contains('"') {
        format!("\"{}\"", s)
    } else {
        format!("'{}'", s.replace('\'', "\\'"))
    }
}

// The AU-1 denial message, byte-identical between the AST engine and
// the VM (host interpreter.py exec_capability).
fn capability_denied_msg(name: &str) -> String {
    format!(
        "capability {} is not available; the program cannot grant itself capabilities (this is the safety gate)",
        py_repr(name)
    )
}

struct Engine {
    frames: Vec<Frame>,
    loop_depth: usize,
    call_depth: usize,
    // Queue-16: mirrors host Interpreter.functions (interpreter.py 107,
    // 367-368) - user function names in EXECUTION order, deduped by name.
    // Feeds the describe() builtin.
    declared_fns: Vec<String>,
    // Queue 17 inc 3: agent/goal/intent state and the audit log.
    agent_state: AgentState,
    // use: directory that relative import paths resolve against.
    // Starts at "." (process cwd), matching the host's Interpreter
    // base_dir init (interpreter.py 113); rebased to each importing
    // file's directory while a `use` body runs (host exec_use).
    base_dir: PathBuf,
}

impl Engine {
    fn new() -> Self {
        Engine {
            frames: vec![Rc::new(RefCell::new(Vec::new()))],
            loop_depth: 0,
            call_depth: 0,
            declared_fns: Vec::new(),
            agent_state: AgentState::default(),
            base_dir: PathBuf::from("."),
        }
    }

    // define() writes to the current frame only (host Env.define).
    fn define(&mut self, name: &str, value: Value) {
        let mut vars = self.frames.last_mut().unwrap().borrow_mut();
        if let Some(slot) = vars.iter_mut().find(|(n, _)| n == name) {
            slot.1 = value;
        } else {
            vars.push((name.to_string(), value));
        }
    }

    fn lookup(&self, name: &str) -> Option<Value> {
        for frame in self.frames.iter().rev() {
            let vars = frame.borrow();
            if let Some((_, v)) = vars.iter().rev().find(|(n, _)| n == name) {
                return Some(v.clone());
            }
        }
        None
    }

    // set() walks frames innermost-first and writes the innermost
    // existing binding (host Env.set).
    fn set(&mut self, name: &str, value: Value, line: usize) -> Result<(), RuntimeError> {
        for frame in self.frames.iter().rev() {
            let mut vars = frame.borrow_mut();
            if let Some(slot) = vars.iter_mut().find(|(n, _)| n == name) {
                slot.1 = value;
                return Ok(());
            }
        }
        Err(RuntimeError::new(
            format!(
                "cannot assign to undefined variable '{}'; use 'let'",
                name
            ),
            line,
        ))
    }

    // _lookup_function: nearest binding that is a function; a
    // non-function binding of the same name is skipped, search
    // continues outward (host semantics).
    fn lookup_fn(&self, name: &str) -> Option<Rc<FnDef>> {
        for frame in self.frames.iter().rev() {
            let vars = frame.borrow();
            if let Some((_, Value::Fn(f))) = vars.iter().rev().find(|(n, _)| n == name) {
                return Some(f.clone());
            }
        }
        None
    }

    fn run_program(&mut self, stmts: &[Stmt]) -> Result<Ctrl, RuntimeError> {
        for st in stmts {
            match self.exec_stmt(st)? {
                Ctrl::Normal => {}
                other => return Ok(other),
            }
        }
        Ok(Ctrl::Normal)
    }

    fn exec_stmt(&mut self, st: &Stmt) -> Result<Ctrl, RuntimeError> {
        match st {
            Stmt::Let(name, expr) => {
                let v = self.eval(expr)?;
                self.define(name, v);
                Ok(Ctrl::Normal)
            }
            Stmt::Assign(name, expr, ln) => {
                let v = self.eval(expr)?;
                self.set(name, v, *ln)?;
                Ok(Ctrl::Normal)
            }
            Stmt::AssignIndex(name, idx_exprs, expr, ln) => {
                // Evaluation order matches the host: all indexes, then
                // the value, then the container lookup, then exactly
                // one write. Any failure before the write leaves the
                // container untouched.
                let mut idxs = Vec::new();
                for e in idx_exprs {
                    idxs.push(self.eval(e)?);
                }
                let value = self.eval(expr)?;
                let mut obj = self.lookup(name).ok_or_else(|| {
                    RuntimeError::new(format!("undefined variable '{}'", name), *ln)
                })?;
                write_path(&mut obj, &idxs, value).map_err(|m| RuntimeError::new(m, *ln))?;
                self.set(name, obj, *ln)?;
                Ok(Ctrl::Normal)
            }
            Stmt::If(cond, then_body, else_body) => {
                let c = self.eval(cond)?;
                if truthy(&c) {
                    self.exec_block(then_body)
                } else if let Some(eb) = else_body {
                    self.exec_block(eb)
                } else {
                    Ok(Ctrl::Normal)
                }
            }
            Stmt::While(cond, body) => {
                self.loop_depth += 1;
                let result = self.run_while(cond, body);
                self.loop_depth -= 1;
                result
            }
            Stmt::For(name, iter_expr, body, ln) => {
                let iterable = self.eval(iter_expr)?;
                let items = match iterable {
                    Value::List(l) => l,
                    other => {
                        return Err(RuntimeError::new(
                            format!("for-in expects a list, got {}", stringify(&other)),
                            *ln,
                        ))
                    }
                };
                self.loop_depth += 1;
                let mut result = Ok(Ctrl::Normal);
                for item in items {
                    // The loop variable lives in the frame surrounding
                    // the block, redefined each iteration (host does
                    // env.define in the enclosing env).
                    self.define(name, item);
                    match self.exec_block(body) {
                        Ok(Ctrl::Break(_)) => break,
                        Ok(Ctrl::Continue(_)) => continue,
                        Ok(Ctrl::Return(v)) => {
                            result = Ok(Ctrl::Return(v));
                            break;
                        }
                        Ok(Ctrl::Normal) => {}
                        Err(e) => {
                            result = Err(e);
                            break;
                        }
                    }
                }
                self.loop_depth -= 1;
                result
            }
            Stmt::Fn(name, params, body, ln) => {
                let f = Rc::new(FnDef {
                    name: name.clone(),
                    params: params.clone(),
                    body: body.clone(),
                    captured: self.frames.clone(),
                    line: *ln,
                    vcode: None,
                });
                self.define(name, Value::Fn(f));
                // Host mirror: exec_fn appends user function names in
                // execution order, deduped by name (interpreter.py 367-368).
                if !self.declared_fns.iter().any(|n| n == name) {
                    self.declared_fns.push(name.clone());
                }
                Ok(Ctrl::Normal)
            }
            // Queue 17 inc 3 (host mirror: interpreter.py 370-400). The
            // agent body runs in the caller's environment - exec_agent has
            // no scope of its own, so `let` inside an agent leaks (host-
            // probe-pinned). The body's control result is returned
            // unchanged: a `return` inside an agent returns from the
            // enclosing function and a `break` ends the enclosing loop,
            // matching the host's direct exec_stmt loop.
            Stmt::Agent(name, body, _ln) => {
                self.agent_state.register_agent(name);
                self.run_program(body)
            }
            // Goals are stored for describe() but never made callable: the
            // host keeps them in self.goals only (interpreter.py 378-382)
            // and run_goal is a host-only entry point. Re-declaring a goal
            // replaces it by name while keeping its insertion slot.
            Stmt::Goal(name, body, ln) => {
                let f = Rc::new(FnDef {
                    name: format!("goal:{}", name),
                    params: Vec::new(),
                    body: body.clone(),
                    captured: self.frames.clone(),
                    line: *ln,
                    vcode: None,
                });
                self.agent_state.register_goal(name.clone(), f);
                Ok(Ctrl::Normal)
            }
            Stmt::Intent(text, _ln) => {
                self.agent_state.register_intent(text);
                Ok(Ctrl::Normal)
            }
            // AU-1: the native capability registry is always empty, so a
            // capability statement is always denied. The audit entry is
            // pushed BEFORE the error, matching exec_capability ordering.
            Stmt::Capability(name, ln) => {
                self.agent_state
                    .audit_entry("capability_denied", name, *ln);
                Err(RuntimeError::new(capability_denied_msg(name), *ln))
            }
            Stmt::Return(expr, ln) => {
                if self.call_depth == 0 {
                    return Err(RuntimeError::new("'return' outside of a function", *ln));
                }
                let v = match expr {
                    Some(e) => self.eval(e)?,
                    None => Value::Null,
                };
                Ok(Ctrl::Return(v))
            }
            Stmt::Break(ln) => {
                if self.loop_depth == 0 {
                    return Err(RuntimeError::new("'break' outside of a loop", *ln));
                }
                Ok(Ctrl::Break(*ln))
            }
            Stmt::Continue(ln) => {
                if self.loop_depth == 0 {
                    return Err(RuntimeError::new("'continue' outside of a loop", *ln));
                }
                Ok(Ctrl::Continue(*ln))
            }
            Stmt::Try(body, fallback) => match self.exec_block(body) {
                // Only Err is caught; Break/Continue/Return propagate
                // through try, like the host. The err binding is the
                // host's str(exc), which includes the line prefix.
                Ok(c) => Ok(c),
                Err(e) => {
                    self.define("err", Value::Str(e.to_string()));
                    match fallback {
                        Fallback::Block(stmts) => self.exec_block(stmts),
                        Fallback::Expr(expr) => {
                            self.eval(expr)?;
                            Ok(Ctrl::Normal)
                        }
                    }
                }
            },
            Stmt::Expr(expr) => {
                self.eval(expr)?;
                Ok(Ctrl::Normal)
            }
            Stmt::Use(path, ln) => self.exec_use(path, *ln),
        }
    }

    fn run_while(&mut self, cond: &Expr, body: &[Stmt]) -> Result<Ctrl, RuntimeError> {
        while truthy(&self.eval(cond)?) {
            match self.exec_block(body)? {
                Ctrl::Break(_) => break,
                Ctrl::Continue(_) => continue,
                Ctrl::Return(v) => return Ok(Ctrl::Return(v)),
                Ctrl::Normal => {}
            }
        }
        Ok(Ctrl::Normal)
    }

    fn exec_block(&mut self, stmts: &[Stmt]) -> Result<Ctrl, RuntimeError> {
        self.frames.push(Rc::new(RefCell::new(Vec::new())));
        let result = self.run_program(stmts);
        self.frames.pop();
        result
    }

    // use (host mirror: interpreter.py exec_use). Resolves the path
    // against base_dir (unless absolute), loads and parses the file,
    // then runs its statements INLINE in this scope - no frame push
    // (exec_block would be wrong), so `let`s in an imported file land
    // in the caller's frame, exactly like the host. Values are
    // discarded; control signals (break/continue/return) propagate.
    // base_dir is rebased to the imported file's directory for the
    // duration (nested use re-bases further) and restored on every
    // path, like the host's saved_dir/finally.
    fn exec_use(&mut self, path: &str, ln: usize) -> Result<Ctrl, RuntimeError> {
        let full = if Path::new(path).is_absolute() {
            PathBuf::from(path)
        } else {
            self.base_dir.join(path)
        };
        // use only loads Bruh modules; the extension is checked before
        // any file is opened (host parity: interpreter.py exec_use).
        if !path.to_ascii_lowercase().ends_with(".bru") {
            return Err(RuntimeError::new(
                format!(
                    "use: '{}' is not a .bru module; use only loads .bru files",
                    path
                ),
                ln,
            ));
        }
        let source = fs::read_to_string(&full).map_err(|e| {
            // Documented divergence: the host embeds Python's OSError
            // text ("[Errno 2] No such file or directory: ..."); the
            // native build embeds Rust's io::Error Display. Only the
            // success path is held to byte parity (differential
            // fixtures cover success cases only).
            RuntimeError::new(format!("use: cannot load '{}': {}", path, e), ln)
        })?;
        // Lex/parse errors from an imported file carry the imported
        // file's own line numbers, already prefixed; propagate them raw
        // so the message is not double-prefixed (host propagates
        // imported-file ParseErrors unwrapped).
        let toks = tokenize(&source).map_err(RuntimeError::raw)?;
        let program = Parser::new(toks).parse_program().map_err(RuntimeError::raw)?;
        // Rebase: host uses dirname(abspath(full)); canonicalize also
        // resolves symlinks, with a lexical-parent fallback.
        let next_base = full
            .canonicalize()
            .ok()
            .and_then(|c| c.parent().map(|p| p.to_path_buf()))
            .or_else(|| full.parent().map(|p| p.to_path_buf()))
            .unwrap_or_else(|| PathBuf::from("."));
        let saved = std::mem::replace(&mut self.base_dir, next_base);
        let mut signal = Ctrl::Normal;
        let mut failure = None;
        for st in &program {
            match self.exec_stmt(st) {
                Ok(Ctrl::Normal) => {}
                Ok(other) => {
                    signal = other;
                    break;
                }
                Err(e) => {
                    failure = Some(e);
                    break;
                }
            }
        }
        self.base_dir = saved;
        match failure {
            Some(e) => Err(e),
            None => Ok(signal),
        }
    }

    fn call_function(&mut self, f: &Rc<FnDef>, args: Vec<Value>) -> Result<Value, RuntimeError> {
        if args.len() != f.params.len() {
            return Err(RuntimeError::new(
                format!(
                    "{}() takes {} arguments, got {}",
                    f.name,
                    f.params.len(),
                    args.len()
                ),
                f.line,
            ));
        }
        // The call frame sits on top of the closure's captured frames,
        // shared by Rc, so closures mutate their defining environment
        // by reference like the host.
        let saved = std::mem::replace(&mut self.frames, f.captured.clone());
        self.frames.push(Rc::new(RefCell::new(Vec::new())));
        for (p, a) in f.params.iter().zip(args.into_iter()) {
            self.define(p, a);
        }
        self.call_depth += 1;
        let mut out: Result<Value, RuntimeError> = Ok(Value::Null);
        for st in f.body.iter() {
            match self.exec_stmt(st) {
                Ok(Ctrl::Return(v)) => {
                    out = Ok(v);
                    break;
                }
                Ok(Ctrl::Break(l)) => {
                    out = Err(RuntimeError::new(
                        format!("'break' cannot escape function '{}'", f.name),
                        l,
                    ));
                    break;
                }
                Ok(Ctrl::Continue(l)) => {
                    out = Err(RuntimeError::new(
                        format!("'continue' cannot escape function '{}'", f.name),
                        l,
                    ));
                    break;
                }
                Ok(Ctrl::Normal) => {}
                Err(e) => {
                    out = Err(e);
                    break;
                }
            }
        }
        self.call_depth -= 1;
        self.frames = saved;
        out
    }

    fn eval(&mut self, expr: &Expr) -> Result<Value, RuntimeError> {
        match expr {
            Expr::Num(v, exact) => match exact {
                Some(b) => Ok(Value::Int(b.clone())),
                None => Ok(Value::Float(*v)),
            },
            Expr::Str(s) => Ok(Value::Str(s.clone())),
            Expr::Bool(b) => Ok(Value::Bool(*b)),
            Expr::Null => Ok(Value::Null),
            Expr::Var(name, ln) => self.lookup(name).ok_or_else(|| {
                RuntimeError::new(format!("undefined variable '{}'", name), *ln)
            }),
            Expr::List(items) => {
                // EX-3: left to right, once each.
                let mut out = Vec::new();
                for it in items {
                    out.push(self.eval(it)?);
                }
                Ok(Value::List(out))
            }
            Expr::Map(pairs) => {
                let mut out = Vec::new();
                for (k, v) in pairs {
                    out.push((k.clone(), self.eval(v)?));
                }
                Ok(map_literal(out))
            }
            Expr::Un(op, inner, ln) => {
                let v = self.eval(inner)?;
                unary_op(op, v, *ln)
            }
            Expr::Bin(op, l, r, ln) => self.eval_bin(op, l, r, *ln),
            Expr::Index(obj, idx, ln) => {
                let o = self.eval(obj)?;
                let i = self.eval(idx)?;
                read_index(&o, &i).map_err(|m| RuntimeError::new(m, *ln))
            }
            Expr::Call(name, args, ln) => self.eval_call(name, args, *ln),
        }
    }

    fn eval_bin(&mut self, op: &str, le: &Expr, re: &Expr, line: usize) -> Result<Value, RuntimeError> {
        if op == "and" {
            let left = self.eval(le)?;
            return if truthy(&left) {
                self.eval(re)
            } else {
                Ok(left)
            };
        }
        if op == "or" {
            let left = self.eval(le)?;
            return if truthy(&left) {
                Ok(left)
            } else {
                self.eval(re)
            };
        }
        let left = self.eval(le)?;
        let right = self.eval(re)?;
        binary_op(op, left, right, line)
    }

    // eval_call evaluates every argument first (host order), then
    // dispatches: builtins take precedence, then user functions.
    fn eval_call(&mut self, name: &str, args: &[Expr], line: usize) -> Result<Value, RuntimeError> {
        let mut vals = Vec::new();
        for a in args {
            vals.push(self.eval(a)?);
        }
        if is_builtin_name(name) {
            let declared = self.declared_fns.clone();
            let agents = self.agent_state.agents.clone();
            let intents = self.agent_state.intents.clone();
            let goals = self.agent_state.goal_names();
            let audit_log = self.agent_state.audit_log.clone();
            // The AST tier always passes an empty grant list (AU-1);
            // only the VM agent path supplies the --grant registry.
            let caps: Vec<String> = Vec::new();
            let state = BuiltinState {
                declared: &declared,
                agents: &agents,
                intents: &intents,
                goals: &goals,
                audit_log: &audit_log,
                capabilities: &caps,
            };
            return call_builtin(name, vals, line, &state, &mut |f, a| self.call_function(f, a));
        }
        // Builtins take precedence, then user functions; a
        // non-function binding under the same name is skipped
        // and the search continues outward (host semantics).
        if let Some(f) = self.lookup_fn(name) {
            return self.call_function(&f, vals);
        }
        Err(RuntimeError::new(
            format!("unknown function or capability '{}'", name),
            line,
        ))
    }
}

// ---------------------------------------------------------------------------
// Shared operator and builtin semantics
//
// The AST engine and the VM (vm.rs) both route through these so the two
// execution tiers cannot drift: one implementation of every operator and
// builtin, byte-identical error text (queue 15, docs/native-spec.md).
// `invoke` calls a user function (Engine::call_function or Vm::run_function);
// builtins share it so map/filter/reduce work over closures in both tiers.
// ---------------------------------------------------------------------------

fn binary_op(op: &str, left: Value, right: Value, line: usize) -> Result<Value, RuntimeError> {
    if op == "==" {
        return Ok(Value::Bool(eq_values(&left, &right)));
    }
    if op == "!=" {
        return Ok(Value::Bool(!eq_values(&left, &right)));
    }
    if op == "<" || op == "<=" || op == ">" || op == ">=" {
        match (&left, &right) {
            (Value::Str(_), Value::Str(_)) => {}
            (x, y) if cmp_number(x).is_some() && cmp_number(y).is_some() => {}
            _ => {
                return Err(RuntimeError::new(
                    format!(
                        // Single quotes mirror the host's Python {op!r} repr.
                        "comparison '{}' needs two numbers or two strings, got {} and {}",
                        op,
                        stringify(&left),
                        stringify(&right)
                    ),
                    line,
                ))
            }
        };
        let res = match op {
            "<" => left_lt(&left, &right),
            "<=" => !left_gt(&left, &right),
            ">" => left_gt(&left, &right),
            _ => !left_lt(&left, &right),
        };
        return Ok(Value::Bool(res));
    }
    if op == "+" {
        if matches!(left, Value::Str(_)) || matches!(right, Value::Str(_)) {
            if (is_number(&left) && matches!(right, Value::Str(_)))
                || (matches!(left, Value::Str(_)) && is_number(&right))
            {
                return Err(RuntimeError::new(
                    "use str() to convert numbers before concatenating with +",
                    line,
                ));
            }
            return Ok(Value::Str(stringify(&left) + &stringify(&right)));
        }
        if let (Value::List(xs), Value::List(ys)) = (&left, &right) {
            let mut out = xs.clone();
            out.extend(ys.clone());
            return Ok(Value::List(out));
        }
        if is_number(&left) && is_number(&right) {
            return arith(&left, &right, "+", line);
        }
        return Err(RuntimeError::new(
            format!("cannot add {} and {}", stringify(&left), stringify(&right)),
            line,
        ));
    }
    if op == "-" || op == "*" || op == "/" || op == "%" {
        if !is_number(&left) || !is_number(&right) {
            let bad = if !is_number(&left) { &left } else { &right };
            return Err(RuntimeError::new(
                format!(
                    "operator '{}' expects numbers, got {}",
                    op,
                    stringify(bad)
                ),
                line,
            ));
        }
        return arith(&left, &right, op, line);
    }
    Err(RuntimeError::new(
        format!("unknown operator '{}'", op),
        line,
    ))
}

fn unary_op(op: &str, v: Value, line: usize) -> Result<Value, RuntimeError> {
    if op == "-" {
        // The host accepts bools (isinstance(True, (int, float)) holds),
        // so -true is the integer -1, not an error.
        if let Value::Bool(b) = v {
            return Ok(Value::Int(Big::from_i64(if b { -1 } else { 0 })));
        }
        match v {
            Value::Int(i) => Ok(Value::Int(i.neg())),
            Value::Float(f) => Ok(Value::Float(-f)),
            _ => Err(RuntimeError::new(
                format!("unary '-' expects a number, got {}", stringify(&v)),
                line,
            )),
        }
    } else {
        Ok(Value::Bool(!truthy(&v)))
    }
}

fn is_builtin_name(name: &str) -> bool {
    matches!(
        name,
        "print" | "str" | "len" | "num" | "error" | "map" | "filter" | "reduce" | "keys"
            | "sort" | "range" | "describe" | "audit"
    )
}

// The host's complete builtin set (interpreter.py builtins dict, probe-
// pinned via describe()): after describe/audit landed natively the engine
// implements exactly this set, so describe() reports the native engine's
// own builtins honestly and matches the host byte-for-byte.
const HOST_BUILTINS: &[&str] = &[
    "audit", "describe", "error", "filter", "keys", "len", "map", "num",
    "print", "range", "reduce", "sort", "str",
];

// Python json.dumps(obj, indent=2) shape for the describe() payload:
// fixed key order from interpreter.py 280-290, empty lists collapse to
// "[]", non-empty lists render one item per line at two 2-space indents,
// and there is no trailing newline (print() supplies it). Queue 17 inc 3:
// agents/intents/goals carry the engine's real registration state.
// Queue 17 inc 4: capabilities carries the live grant list (empty on the
// AST tier, AU-1; the VM agent path passes its --grant grants).
fn describe_json(state: &BuiltinState) -> String {
    let mut s = String::from("{\n  \"language\": \"bruh\",\n  \"version\": \"0.3\",\n");
    push_json_string_list(&mut s, "agents", state.agents, true);
    push_json_string_list(&mut s, "intents", state.intents, true);
    push_json_string_list(&mut s, "goals", state.goals, true);
    push_json_string_list(&mut s, "capabilities", state.capabilities, true);
    push_json_string_list(&mut s, "functions", state.declared, true);
    let builtins: Vec<String> = HOST_BUILTINS.iter().map(|b| b.to_string()).collect();
    push_json_string_list(&mut s, "builtins", &builtins, false);
    s.push('}');
    s
}

fn push_json_string_list(s: &mut String, key: &str, items: &[String], more_keys_follow: bool) {
    s.push_str("  \"");
    s.push_str(key);
    s.push_str("\": ");
    if items.is_empty() {
        s.push_str("[]");
    } else {
        s.push_str("[\n");
        let last = items.len() - 1;
        for (i, item) in items.iter().enumerate() {
            s.push_str("    ");
            s.push_str(&json_quote(item));
            if i < last {
                s.push(',');
            }
            s.push('\n');
        }
        s.push_str("  ]");
    }
    if more_keys_follow {
        s.push_str(",\n");
    } else {
        s.push('\n');
    }
}

// JSON string escaping per json.dumps defaults (ensure_ascii): quotes and
// backslashes escaped, control characters as lowercase \uXXXX.
fn json_quote(item: &str) -> String {
    let mut out = String::with_capacity(item.len() + 2);
    out.push('"');
    for c in item.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn print_text(vals: &[Value], line: usize) -> Result<String, RuntimeError> {
    if vals.len() != 1 {
        return Err(RuntimeError::new(
            format!("print() takes 1-1 arguments, got {}", vals.len()),
            line,
        ));
    }
    Ok(stringify(&vals[0]))
}

// The registration state describe() and audit() read from, gathered by
// whichever engine is executing. Both tiers fill it from their own
// AgentState: declared = user-function registry (execution order,
// deduped), agents/intents in registration order, goals sorted by name
// (host describe() sorts them), audit_log as appended.
struct BuiltinState<'a> {
    declared: &'a [String],
    agents: &'a [String],
    intents: &'a [String],
    goals: &'a [String],
    audit_log: &'a [Value],
    // Queue 17 inc 4: the live capability grants (AU-1 reference
    // monitor). The AST engine passes an empty list; the VM agent path
    // passes the interpreter's granted list so describe() reports it.
    capabilities: &'a [String],
}

// The single builtin implementation. `invoke` runs a user function with
// the given arguments; it is the only way map/filter/reduce touch
// closures, so builtin behavior is identical in the AST engine and the VM.
fn call_builtin(
    name: &str,
    vals: Vec<Value>,
    line: usize,
    state: &BuiltinState,
    invoke: &mut dyn FnMut(&Rc<FnDef>, Vec<Value>) -> Result<Value, RuntimeError>,
) -> Result<Value, RuntimeError> {
    match name {
        "print" => {
            println!("{}", print_text(&vals, line)?);
            Ok(Value::Null)
        }
        "str" => {
            if vals.len() != 1 {
                return Err(RuntimeError::new(
                    format!("str() takes 1-1 arguments, got {}", vals.len()),
                    line,
                ));
            }
            Ok(Value::Str(stringify(&vals[0])))
        }
        "len" => {
            if vals.len() != 1 {
                return Err(RuntimeError::new(
                    format!("len() takes 1-1 arguments, got {}", vals.len()),
                    line,
                ));
            }
            match &vals[0] {
                Value::Str(s) => Ok(Value::Int(Big::from_i64(s.chars().count() as i64))),
                Value::List(l) => Ok(Value::Int(Big::from_i64(l.len() as i64))),
                other => Err(RuntimeError::new(
                    format!("len() expects string or list, got {}", type_name(other)),
                    line,
                )),
            }
        }
        "num" => {
            if vals.len() != 1 {
                return Err(RuntimeError::new(
                    format!("num() takes 1-1 arguments, got {}", vals.len()),
                    line,
                ));
            }
            match &vals[0] {
                Value::Int(_) | Value::Float(_) => Ok(vals[0].clone()),
                Value::Str(s) => {
                    // The host tries int() then float(); exact digit runs
                    // become arbitrary-precision ints, matching it.
                    if let Some(b) = Big::from_str(s.trim()) {
                        return Ok(Value::Int(b));
                    }
                    if let Ok(f) = s.trim().parse::<f64>() {
                        return Ok(Value::Float(f));
                    }
                    Err(RuntimeError::new(
                        format!("num(): cannot parse '{}'", s),
                        line,
                    ))
                }
                other => Err(RuntimeError::new(
                    format!("num(): cannot parse '{}'", stringify(other)),
                    line,
                )),
            }
        }
        "error" => {
            if vals.len() != 1 {
                return Err(RuntimeError::new(
                    format!("error() takes 1-1 arguments, got {}", vals.len()),
                    line,
                ));
            }
            Err(RuntimeError::new(stringify(&vals[0]), line))
        }
        // Queue-16 parity builtins. describe() renders the host's exact
        // json.dumps(obj, indent=2) shape (interpreter.py 183-185, 280-290);
        // audit() returns the engine's audit log - queue 17 inc 3 entries
        // carry real capability_denied records; capability_granted,
        // capability_call and goal_run events remain host-only.
        "describe" | "audit" => {
            if !vals.is_empty() {
                return Err(RuntimeError::new(
                    format!("{}() takes 0-0 arguments, got {}", name, vals.len()),
                    line,
                ));
            }
            if name == "describe" {
                Ok(Value::Str(describe_json(state)))
            } else {
                Ok(Value::List(state.audit_log.to_vec()))
            }
        }
        "map" | "filter" | "reduce" => {
            let (min_args, max_args) = if name == "reduce" { (2, 3) } else { (2, 2) };
            if !(min_args <= vals.len() && vals.len() <= max_args) {
                return Err(RuntimeError::new(
                    format!(
                        "{}() takes {}-{} arguments, got {}",
                        name,
                        min_args,
                        max_args,
                        vals.len()
                    ),
                    line,
                ));
            }
            // Host _check_hof: function first, then list, each
            // reported with stringify() of the actual value.
            let fn_val = vals[0].clone();
            let list_val = vals[1].clone();
            let f = match &fn_val {
                Value::Fn(f) => f.clone(),
                other => {
                    return Err(RuntimeError::new(
                        format!(
                            "{}() expects a function as first argument, got {}",
                            name,
                            stringify(other)
                        ),
                        line,
                    ))
                }
            };
            let items = match &list_val {
                Value::List(l) => l.clone(),
                other => {
                    return Err(RuntimeError::new(
                        format!(
                            "{}() expects a list, got {}",
                            name,
                            stringify(other)
                        ),
                        line,
                    ))
                }
            };
            match name {
                "map" => {
                    let mut out = Vec::new();
                    for x in items {
                        out.push(invoke(&f, vec![x])?);
                    }
                    Ok(Value::List(out))
                }
                "filter" => {
                    let mut out = Vec::new();
                    for x in items {
                        if truthy(&invoke(&f, vec![x.clone()])?) {
                            out.push(x);
                        }
                    }
                    Ok(Value::List(out))
                }
                _ => {
                    // reduce: 3 args means an explicit initial value;
                    // 2 args on an empty list is an error (host text).
                    let (mut acc, rest) = if vals.len() == 3 {
                        (vals[2].clone(), items)
                    } else if items.is_empty() {
                        return Err(RuntimeError::new(
                            "reduce() of empty list with no initial value",
                            line,
                        ));
                    } else {
                        let mut it = items.into_iter();
                        (it.next().unwrap(), it.collect::<Vec<_>>())
                    };
                    for x in rest {
                        acc = invoke(&f, vec![acc, x])?;
                    }
                    Ok(acc)
                }
            }
        }
        "keys" => {
            if vals.len() != 1 {
                return Err(RuntimeError::new(
                    format!("keys() takes 1-1 arguments, got {}", vals.len()),
                    line,
                ));
            }
            match &vals[0] {
                Value::Map(m) => Ok(Value::List(
                    m.iter().map(|(k, _)| Value::Str(k.clone())).collect(),
                )),
                other => Err(RuntimeError::new(
                    format!("keys() expects a map, got {}", stringify(other)),
                    line,
                )),
            }
        }
        "sort" => {
            if vals.len() != 1 {
                return Err(RuntimeError::new(
                    format!("sort() takes 1-1 arguments, got {}", vals.len()),
                    line,
                ));
            }
            let items = match &vals[0] {
                Value::List(l) => l.clone(),
                other => {
                    return Err(RuntimeError::new(
                        format!("sort() expects a list, got {}", stringify(other)),
                        line,
                    ))
                }
            };
            let all_numbers = !items.is_empty()
                && items.iter().all(|x| matches!(x, Value::Int(_) | Value::Float(_)));
            let all_strings = !items.is_empty() && items.iter().all(|x| matches!(x, Value::Str(_)));
            if all_numbers {
                // Stable numeric sort across int/float, like Python's
                // sorted() on a homogeneous numeric list. NaN has no
                // ordering: treat NaN comparisons as Equal (stable sort
                // keeps the list intact) instead of panicking the way
                // unwrap() on partial_cmp would - peer review fix 9.
                let mut sorted = items;
                sorted.sort_by(|a, b| {
                    let x = as_number(a).unwrap_or(0.0);
                    let y = as_number(b).unwrap_or(0.0);
                    x.partial_cmp(&y).unwrap_or(std::cmp::Ordering::Equal)
                });
                Ok(Value::List(sorted))
            } else if all_strings {
                let mut sorted = items;
                sorted.sort_by(|a, b| match (a, b) {
                    (Value::Str(x), Value::Str(y)) => x.cmp(y),
                    _ => std::cmp::Ordering::Equal,
                });
                Ok(Value::List(sorted))
            } else if items.is_empty() {
                Ok(Value::List(Vec::new()))
            } else {
                Err(RuntimeError::new(
                    "sort() needs a list of numbers or a list of strings",
                    line,
                ))
            }
        }
        "range" => {
            if !(1..=3).contains(&vals.len()) {
                return Err(RuntimeError::new(
                    format!("range() takes 1-3 arguments, got {}", vals.len()),
                    line,
                ));
            }
            // Host: every argument must be a whole number (booleans
            // are not numbers here); non-integral floats refused too.
            let mut nums = Vec::new();
            for v in &vals {
                match v {
                    Value::Int(i) => nums.push(i.to_f64()),
                    Value::Float(f) if f.fract() == 0.0 => nums.push(*f),
                    _ => {
                        return Err(RuntimeError::new(
                            "range() wants whole numbers",
                            line,
                        ))
                    }
                }
            }
            let (start, stop, step) = match nums.len() {
                1 => (0.0, nums[0], 1.0),
                2 => (nums[0], nums[1], 1.0),
                _ => (nums[0], nums[1], nums[2]),
            };
            if step == 0.0 {
                // The host's Python range() raises an uncaught
                // ValueError here; the native engine reports it as a
                // normal bruh error instead (recorded divergence).
                return Err(RuntimeError::new(
                    "range() step cannot be zero",
                    line,
                ));
            }
            let mut out = Vec::new();
            if step > 0.0 {
                let mut i = start;
                while i < stop {
                    out.push(Value::Int(Big::from_i64(i as i64)));
                    i += step;
                }
            } else {
                let mut i = start;
                while i > stop {
                    out.push(Value::Int(Big::from_i64(i as i64)));
                    i += step;
                }
            }
            Ok(Value::List(out))
        }
        _ => unreachable!("call_builtin called for non-builtin '{}'", name),
    }
}
fn left_lt(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Str(x), Value::Str(y)) => x < y,
        // Exact big-int ordering before the f64 comparison guard.
        (Value::Int(x), Value::Int(y)) => x.cmp(y) == std::cmp::Ordering::Less,
        (x, y) if cmp_number(x).is_some() && cmp_number(y).is_some() => {
            cmp_number(x).unwrap() < cmp_number(y).unwrap()
        }
        _ => false,
    }
}

fn left_gt(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Str(x), Value::Str(y)) => x > y,
        (Value::Int(x), Value::Int(y)) => x.cmp(y) == std::cmp::Ordering::Greater,
        (x, y) if cmp_number(x).is_some() && cmp_number(y).is_some() => {
            cmp_number(x).unwrap() > cmp_number(y).unwrap()
        }
        _ => false,
    }
}

// Int arithmetic stays integral and exact (bigint, no saturation); any
// float operand promotes to float. "/" is always float. "%" follows
// Python's floor-mod (sign of divisor).
fn arith(left: &Value, right: &Value, op: &str, line: usize) -> Result<Value, RuntimeError> {
    if op == "/" {
        let lf = as_number(left).unwrap();
        let rf = as_number(right).unwrap();
        if rf == 0.0 {
            return Err(RuntimeError::new("division by zero", line));
        }
        return Ok(Value::Float(lf / rf));
    }
    if let (Value::Int(a), Value::Int(b)) = (left, right) {
        let r = match op {
            "%" => {
                if b.is_zero() {
                    return Err(RuntimeError::new("division by zero", line));
                }
                Value::Int(a.floor_mod(b))
            }
            "+" => Value::Int(a.add(b)),
            "-" => Value::Int(a.sub(b)),
            "*" => Value::Int(a.mul(b)),
            other => return Err(RuntimeError::new(format!("unknown operator '{}'", other), line)),
        };
        return Ok(r);
    }
    let lf = as_number(left).unwrap();
    let rf = as_number(right).unwrap();
    let v = match op {
        "%" => {
            if rf == 0.0 {
                return Err(RuntimeError::new("division by zero", line));
            }
            let r = lf % rf;
            if r != 0.0 && ((r < 0.0) != (rf < 0.0)) {
                r + rf
            } else {
                r
            }
        }
        "+" => lf + rf,
        "-" => lf - rf,
        "*" => lf * rf,
        other => return Err(RuntimeError::new(format!("unknown operator '{}'", other), line)),
    };
    Ok(Value::Float(v))
}

// ---------------------------------------------------------------------------
// bruh inspect - read IR-3 snapshot JSONL and render machine evidence
// ---------------------------------------------------------------------------

// Minimal JSON reader for snapshot records. The crate keeps zero
// dependencies, so the reader is hand-rolled and covers exactly the
// JSON subset the VM's snapshot writer emits (objects, arrays, strings,
// integers, floats, booleans, null). It is deliberately strict: any
// deviation is reported with the offending record number.

#[derive(Clone)]
enum JValue {
    Null,
    Bool(bool),
    Int(i128),
    Float(f64),
    Str(String),
    List(Vec<JValue>),
    Map(Vec<(String, JValue)>),
}

struct JsonReader<'a> {
    b: &'a [u8],
    i: usize,
}

impl<'a> JsonReader<'a> {
    fn ws(&mut self) {
        while self.i < self.b.len() && matches!(self.b[self.i], b' ' | b'\t' | b'\r' | b'\n') {
            self.i += 1;
        }
    }
    fn peek(&self) -> Option<u8> {
        self.b.get(self.i).copied()
    }
    fn expect(&mut self, c: u8, what: &str) -> Result<(), String> {
        if self.peek() == Some(c) {
            self.i += 1;
            Ok(())
        } else {
            Err(format!("expected {} at byte {}", what, self.i))
        }
    }
    fn literal(&mut self, word: &str) -> Result<(), String> {
        if self.b[self.i..].starts_with(word.as_bytes()) {
            self.i += word.len();
            Ok(())
        } else {
            Err(format!("expected {} at byte {}", word, self.i))
        }
    }
    fn value(&mut self) -> Result<JValue, String> {
        self.ws();
        match self.peek() {
            Some(b'{') => self.object(),
            Some(b'[') => self.array(),
            Some(b'"') => Ok(JValue::Str(self.string()?)),
            Some(b't') => {
                self.literal("true")?;
                Ok(JValue::Bool(true))
            }
            Some(b'f') => {
                self.literal("false")?;
                Ok(JValue::Bool(false))
            }
            Some(b'n') => {
                self.literal("null")?;
                Ok(JValue::Null)
            }
            Some(c) if c == b'-' || c.is_ascii_digit() => self.number(),
            _ => Err(format!("unexpected byte at {}", self.i)),
        }
    }
    fn object(&mut self) -> Result<JValue, String> {
        self.expect(b'{', "'{'")?;
        let mut pairs = Vec::new();
        self.ws();
        if self.peek() == Some(b'}') {
            self.i += 1;
            return Ok(JValue::Map(pairs));
        }
        loop {
            self.ws();
            let k = self.string()?;
            self.ws();
            self.expect(b':', "':'")?;
            let v = self.value()?;
            pairs.push((k, v));
            self.ws();
            match self.peek() {
                Some(b',') => self.i += 1,
                Some(b'}') => {
                    self.i += 1;
                    return Ok(JValue::Map(pairs));
                }
                _ => return Err(format!("expected ',' or '}}' at byte {}", self.i)),
            }
        }
    }
    fn array(&mut self) -> Result<JValue, String> {
        self.expect(b'[', "'['")?;
        let mut items = Vec::new();
        self.ws();
        if self.peek() == Some(b']') {
            self.i += 1;
            return Ok(JValue::List(items));
        }
        loop {
            let v = self.value()?;
            items.push(v);
            self.ws();
            match self.peek() {
                Some(b',') => self.i += 1,
                Some(b']') => {
                    self.i += 1;
                    return Ok(JValue::List(items));
                }
                _ => return Err(format!("expected ',' or ']' at byte {}", self.i)),
            }
        }
    }
    fn string(&mut self) -> Result<String, String> {
        self.expect(b'"', "a string")?;
        let mut s = String::new();
        loop {
            let c = match self.b.get(self.i) {
                Some(c) => *c,
                None => return Err("unterminated string".into()),
            };
            self.i += 1;
            match c {
                b'"' => return Ok(s),
                b'\\' => {
                    let e = match self.b.get(self.i) {
                        Some(e) => *e,
                        None => return Err("unterminated escape".into()),
                    };
                    self.i += 1;
                    match e {
                        b'"' => s.push('"'),
                        b'\\' => s.push('\\'),
                        b'n' => s.push('\n'),
                        b'r' => s.push('\r'),
                        b't' => s.push('\t'),
                        b'u' => {
                            if self.i + 4 > self.b.len() {
                                return Err("truncated \\u escape".into());
                            }
                            let hex = std::str::from_utf8(&self.b[self.i..self.i + 4])
                                .map_err(|_| "bad \\u escape".to_string())?;
                            let n = u32::from_str_radix(hex, 16)
                                .map_err(|_| "bad \\u escape".to_string())?;
                            // Surrogate pairs: the host's ensure_ascii
                            // writer emits non-BMP characters as pairs,
                            // so requests echo them back as \uD800-style
                            // escapes; recombine a well-formed pair. A
                            // lone surrogate degrades to U+FFFD (the
                            // host keeps it; documented divergence).
                            let mut cp = None;
                            if (0xD800..0xDC00).contains(&n)
                                && self.i + 6 <= self.b.len()
                                && self.b[self.i] == b'\\'
                                && self.b[self.i + 1] == b'u'
                            {
                                if let Ok(hex2) =
                                    std::str::from_utf8(&self.b[self.i + 2..self.i + 6])
                                {
                                    if let Ok(n2) = u32::from_str_radix(hex2, 16) {
                                        if (0xDC00..0xE000).contains(&n2) {
                                            cp = char::from_u32(
                                                0x10000 + ((n - 0xD800) << 10) + (n2 - 0xDC00),
                                            );
                                            self.i += 6;
                                        }
                                    }
                                }
                            }
                            if cp.is_none() {
                                cp = char::from_u32(n);
                                self.i += 4;
                            }
                            s.push(cp.unwrap_or('\u{fffd}'));
                        }
                        _ => return Err("unknown escape".into()),
                    }
                }
                0..=0x1f => return Err("unescaped control character".into()),
                0x20..=0x7f => s.push(c as char),
                _ => {
                    let start = self.i - 1;
                    let mut end = self.i;
                    while end < self.b.len() && self.b[end] & 0xc0 == 0x80 {
                        end += 1;
                    }
                    s.push_str(std::str::from_utf8(&self.b[start..end])
                        .map_err(|_| "bad UTF-8 in string")?);
                    self.i = end;
                }
            }
        }
    }
    fn number(&mut self) -> Result<JValue, String> {
        let start = self.i;
        if self.peek() == Some(b'-') {
            self.i += 1;
        }
        while self
            .peek()
            .map(|c| c.is_ascii_digit() || c == b'.' || c == b'e' || c == b'E' || c == b'+' || c == b'-')
            .unwrap_or(false)
        {
            self.i += 1;
        }
        let text = std::str::from_utf8(&self.b[start..self.i])
            .map_err(|_| "bad number".to_string())?;
        let unsigned = text.trim_start_matches('-');
        if unsigned.starts_with('0') && unsigned.as_bytes().get(1).is_some_and(u8::is_ascii_digit) {
            return Err("leading zero in number".into());
        }
        if let Some((_, fraction)) = text.split_once('.') {
            if !fraction.as_bytes().first().is_some_and(u8::is_ascii_digit) {
                return Err("missing digits after decimal point".into());
            }
        }
        if text.contains('.') || text.contains('e') || text.contains('E') {
            match text.parse::<f64>() {
                Ok(f) if f.is_finite() => Ok(JValue::Float(f)),
                _ => Err(format!("bad float '{}'", text)),
            }
        } else {
            // Older writers printed large finite floats in fixed notation.
            match text.parse::<i128>() {
                Ok(i) => Ok(JValue::Int(i)),
                Err(_) => match text.parse::<f64>() {
                    Ok(f) if f.is_finite() => Ok(JValue::Float(f)),
                    _ => Err(format!("bad integer '{}'", text)),
                },
            }
        }
    }
}

// Snapshot record, parsed from one JSONL line.
struct SnapshotRecord {
    seq: i128,
    pc: i128,
    instr: String,
    ticks: i128,
    budget: Option<i128>,
    stack: Vec<JValue>,
    frames: Vec<Vec<(String, JValue)>>,
    calls: Vec<String>,
    loops: Vec<(String, i128)>,
    traps: Vec<i128>,
    grants: usize,
}

fn jget<'v>(v: &'v JValue, key: &str) -> Option<&'v JValue> {
    if let JValue::Map(pairs) = v {
        pairs.iter().find(|(k, _)| k == key).map(|(_, v)| v)
    } else {
        None
    }
}

fn trace_json(line: &str) -> Result<JValue, String> {
    let mut r = JsonReader {
        b: line.as_bytes(),
        i: 0,
    };
    let v = r.value()?;
    r.ws();
    if r.peek().is_some() {
        return Err(format!("trailing data at byte {}", r.i));
    }
    Ok(v)
}

struct TraceEnd {
    each: u64,
    ticks: u64,
    budget: Option<u64>,
    failed: bool,
}

fn trace_end(v: &JValue) -> Result<TraceEnd, String> {
    if !matches!(jget(v, "end"), Some(JValue::Int(2))) {
        return Err("missing v2 end record, regenerate with --snapshot-out".into());
    }
    let counter = |name: &str| match jget(v, name) {
        Some(JValue::Int(n)) => u64::try_from(*n).map_err(|_| format!("invalid {}", name)),
        _ => Err(format!("missing or invalid {}", name)),
    };
    let each = counter("each")?;
    let ticks = counter("ticks")?;
    let budget = match jget(v, "budget") {
        Some(JValue::Null) => None,
        _ => Some(counter("budget")?),
    };
    if each == 0 || budget.is_some_and(|b| ticks > b) {
        return Err("invalid trace cadence or dispatch count".into());
    }
    let failed = match jget(v, "error") {
        Some(JValue::Null) => false,
        Some(JValue::Str(_)) => true,
        _ => return Err("invalid end error".into()),
    };
    for field in ["prints", "stack", "frames", "calls", "loops", "traps", "grants"] {
        if !matches!(jget(v, field), Some(JValue::List(_))) {
            return Err(format!("invalid end field {}", field));
        }
    }
    Ok(TraceEnd { each, ticks, budget, failed })
}

fn parse_record(v: JValue, n: usize) -> Result<SnapshotRecord, String> {
    let bad = |what: &str| format!("record {}: bad {}", n, what);
    let int_field = |v: &JValue, what: &str| match v {
        JValue::Int(i) => Ok(*i),
        _ => Err(bad(what)),
    };
    let seq = match jget(&v, "seq") {
        Some(x) => int_field(x, "'seq'")?,
        None => return Err(bad("missing 'seq'")),
    };
    let pc = match jget(&v, "pc") {
        Some(x) => int_field(x, "'pc'")?,
        None => return Err(bad("missing 'pc'")),
    };
    let instr = match jget(&v, "instr") {
        Some(JValue::Str(s)) => s.clone(),
        Some(_) => return Err(bad("'instr'")),
        None => return Err(bad("missing 'instr'")),
    };
    let ticks = match jget(&v, "ticks") {
        Some(x) => int_field(x, "'ticks'")?,
        None => return Err(bad("missing 'ticks'")),
    };
    let budget = match jget(&v, "budget") {
        Some(JValue::Null) => None,
        Some(x) => Some(int_field(x, "'budget'")?),
        None => return Err(bad("missing 'budget'")),
    };
    let stack = match jget(&v, "stack") {
        Some(JValue::List(l)) => l.to_vec(),
        Some(_) => return Err(bad("'stack'")),
        None => return Err(bad("missing 'stack'")),
    };
    let mut frames = Vec::new();
    if let Some(JValue::List(fl)) = jget(&v, "frames") {
        for frame in fl {
            let mut vars = Vec::new();
            if let JValue::List(vars_l) = frame {
                for entry in vars_l {
                    let name = match jget(entry, "name") {
                        Some(JValue::Str(s)) => s.clone(),
                        _ => return Err(bad("frame variable name")),
                    };
                    let value = jget(entry, "value").cloned().ok_or_else(|| bad("frame variable value"))?;
                    vars.push((name, value));
                }
            } else {
                return Err(bad("'frames'"));
            }
            frames.push(vars);
        }
    } else if jget(&v, "frames").is_some() {
        return Err(bad("'frames'"));
    } else {
        return Err(bad("missing 'frames'"));
    }
    let mut calls = Vec::new();
    if let Some(JValue::List(cl)) = jget(&v, "calls") {
        for c in cl {
            match c {
                JValue::Str(s) => calls.push(s.clone()),
                _ => return Err(bad("'calls'")),
            }
        }
    } else if jget(&v, "calls").is_some() {
        return Err(bad("'calls'"));
    } else {
        return Err(bad("missing 'calls'"));
    }
    let mut loops = Vec::new();
    if let Some(JValue::List(ll)) = jget(&v, "loops") {
        for lc in ll {
            let var = match jget(lc, "var") {
                Some(JValue::Str(s)) => s.clone(),
                _ => return Err(bad("'loops' entry")),
            };
            let idx = match jget(lc, "idx") {
                Some(JValue::Int(i)) => *i,
                _ => return Err(bad("'loops' entry")),
            };
            loops.push((var, idx));
        }
    } else if jget(&v, "loops").is_some() {
        return Err(bad("'loops'"));
    } else {
        return Err(bad("missing 'loops'"));
    }
    let mut traps = Vec::new();
    if let Some(JValue::List(tl)) = jget(&v, "traps") {
        for t in tl {
            match t {
                JValue::Int(i) => traps.push(*i),
                _ => return Err(bad("'traps'")),
            }
        }
    } else if jget(&v, "traps").is_some() {
        return Err(bad("'traps'"));
    } else {
        return Err(bad("missing 'traps'"));
    }
    let grants = match jget(&v, "grants") {
        Some(JValue::List(l)) => l.len(),
        Some(_) => return Err(bad("'grants'")),
        None => return Err(bad("missing 'grants'")),
    };
    Ok(SnapshotRecord {
        seq,
        pc,
        instr,
        ticks,
        budget,
        stack,
        frames,
        calls,
        loops,
        traps,
        grants,
    })
}

// Render a snapshot value for evidence display. Strings are quoted (so
// trailing spaces and empties are visible), everything else follows the
// host's stringify conventions: null/true/false, integer-valued floats
// as integers, lists '[a, b]', maps '{k: v}'.
fn render_jval(v: &JValue) -> String {
    match v {
        JValue::Null => "null".to_string(),
        JValue::Bool(b) => b.to_string(),
        JValue::Int(n) => n.to_string(),
        JValue::Float(f) => format!("{:?}", f),
        JValue::Str(s) => json_quote(s),
        JValue::List(items) => {
            let parts: Vec<String> = items.iter().map(render_jval).collect();
            format!("[{}]", parts.join(", "))
        }
        JValue::Map(pairs) => {
            let parts: Vec<String> = pairs
                .iter()
                .map(|(k, v)| format!("{}: {}", k, render_jval(v)))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

fn print_record_detail(rec: &SnapshotRecord) {
    let budget = match rec.budget {
        Some(b) => b.to_string(),
        None => "null".to_string(),
    };
    println!(
        "seq {}: pc {} instr {} ticks {}/{}",
        rec.seq, rec.pc, rec.instr, rec.ticks, budget
    );
    let vals: Vec<String> = rec.stack.iter().map(render_jval).collect();
    println!("stack ({}): {}", rec.stack.len(), vals.join(", "));
    let frames: Vec<String> = rec
        .frames
        .iter()
        .map(|vars| {
            let parts: Vec<String> = vars
                .iter()
                .map(|(k, v)| format!("{}={}", k, render_jval(v)))
                .collect();
            format!("({})", parts.join(", "))
        })
        .collect();
    println!("frames ({}): {}", rec.frames.len(), frames.join(" | "));
    println!("calls: {}", rec.calls.join(" > "));
    println!(
        "loops ({}) traps ({}) grants ({})",
        rec.loops.len(),
        rec.traps.len(),
        rec.grants
    );
}

fn run_inspect(args: &[String]) -> ! {
    let usage = "usage: bruh inspect <snapshots.jsonl> [--seq N | --all]";
    let mut path: Option<String> = None;
    let mut mode_seq: Option<i128> = None;
    let mut mode_all = false;
    let mut i = 0;
    while i < args.len() {
        if args[i] == "--seq" {
            if i + 1 >= args.len() {
                eprintln!("{}", usage);
                exit(2);
            }
            match args[i + 1].parse::<i128>() {
                Ok(_n) if mode_all => {
                    eprintln!("Error: --seq and --all cannot combine");
                    exit(2);
                }
                Ok(n) => {
                    mode_seq = Some(n);
                }
                Err(_) => {
                    eprintln!("Error: --seq wants an integer");
                    exit(2);
                }
            }
            i += 1;
        } else if args[i] == "--all" {
            if mode_seq.is_some() {
                eprintln!("Error: --seq and --all cannot combine");
                exit(2);
            }
            mode_all = true;
        } else if path.is_none() {
            path = Some(args[i].clone());
        } else {
            eprintln!("{}", usage);
            exit(2);
        }
        i += 1;
    }
    let path = match path {
        Some(p) => p,
        None => {
            eprintln!("{}", usage);
            exit(2);
        }
    };
    let text = match fs::read_to_string(&path) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("Error: cannot read {}: {}", path, e);
            exit(2);
        }
    };
    let mut records: Vec<SnapshotRecord> = Vec::new();
    let mut end = None;
    for (n, line) in text.lines().enumerate() {
        if line.trim().is_empty() {
            continue;
        }
        let fail = |e: String| -> ! {
            eprintln!("Error: snapshot line {}: {}", n + 1, e);
            exit(1);
        };
        if end.is_some() {
            fail("unexpected record after end".into());
        }
        let v = trace_json(line).unwrap_or_else(|e| fail(e));
        if jget(&v, "end").is_some() {
            end = Some(trace_end(&v).unwrap_or_else(|e| fail(e)));
        } else {
            records.push(parse_record(v, n + 1).unwrap_or_else(|e| fail(e)));
        }
    }
    if records.is_empty() && end.is_none() {
        eprintln!("Error: {} contains no snapshot records", path);
        exit(1);
    }
    if mode_seq.is_none() {
        if let Some(end) = &end {
            println!("end ticks={} each={} outcome={}", end.ticks, end.each,
                     if end.failed { "error" } else { "ok" });
            if records.is_empty() {
                exit(0);
            }
        }
    }
    if mode_all {
        for rec in &records {
            println!(
                "seq={} pc={} instr={} ticks={}/{} stack={} frames={} calls={} loops={} traps={} grants={}",
                rec.seq,
                rec.pc,
                rec.instr,
                rec.ticks,
                match rec.budget {
                    Some(b) => b.to_string(),
                    None => "null".to_string(),
                },
                rec.stack.len(),
                rec.frames.len(),
                rec.calls.len(),
                rec.loops.len(),
                rec.traps.len(),
                rec.grants
            );
        }
        exit(0);
    }
    let rec = match mode_seq {
        Some(n) => match records.iter().find(|r| r.seq == n) {
            Some(r) => r,
            None => {
                eprintln!("Error: no snapshot record with seq {}", n);
                exit(1);
            }
        },
        None => records.last().unwrap(),
    };
    print_record_detail(rec);
    exit(0);
}

// bruh verify <program.bru> <snapshots.jsonl>
//
// Compare every sampled state and the final result in canonical writer
// format. A match only describes this trace. Replay executes the program.
fn run_verify(args: &[String]) -> ! {
    let usage = "usage: bruh verify <program.bru> <snapshots.jsonl>";
    let mut positional: Vec<String> = Vec::new();
    for a in args {
        if a.starts_with("--") {
            eprintln!("Error: unknown flag {}", a);
            eprintln!("{}", usage);
            exit(2);
        }
        positional.push(a.clone());
    }
    if positional.len() != 2 {
        eprintln!("{}", usage);
        exit(2);
    }
    let prog_path = &positional[0];
    let evid_path = &positional[1];
    let text = match fs::read_to_string(evid_path) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("Error: cannot read {}: {}", evid_path, e);
            exit(2);
        }
    };
    let end = text.lines().next_back()
        .ok_or_else(|| "empty trace, regenerate with --snapshot-out".to_string())
        .and_then(trace_json)
        .and_then(|v| trace_end(&v))
        .unwrap_or_else(|e| {
            eprintln!("Error: {}", e);
            exit(1);
        });
    if text.lines().count() as u64 - 1 != end.ticks / end.each {
        eprintln!("Error: trace mismatch in sample count");
        exit(1);
    }
    let src = match fs::read_to_string(prog_path) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Error: cannot read {}: {}", prog_path, e);
            exit(2);
        }
    };
    let toks = match tokenize(&src) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("Error: {}", e);
            exit(1);
        }
    };
    let stmts = match Parser::new(toks).parse_program() {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Error: {}", e);
            exit(1);
        }
    };
    let mut vm = vm::Vm::new(end.budget);
    vm.set_replay(text, end.each, end.ticks);
    let result = vm.run_program(&stmts);
    if let Some(e) = vm.trace_error() {
        eprintln!("Error: {}", e);
        exit(1);
    }
    if let Err(e) = result {
        eprintln!("trace matched, execution failed: {}", e);
        exit(1);
    }
    println!("trace matched: {} samples, {} dispatches, outcome=ok",
             end.ticks / end.each, end.ticks);
    exit(0);
}

// ---------------------------------------------------------------------------
// compile subcommand (queue 18 preview of queue 21)
// ---------------------------------------------------------------------------

// The native exe embeds the stage-two toolchain, so 'bruh compile' is
// self-contained: no Python, no runtime file discovery beyond the one
// program being compiled. bruh0 provides the interpreter surface
// compile0.bru needs; compile0 turns bruh source into IR text.
const BRUH0_SRC: &str = include_str!("../../../selfhost/bruh0.bru");
const COMPILE0_SRC: &str = include_str!("../../../selfhost/compile0.bru");

fn run_compile(args: &[String]) -> ! {
    let usage = "usage: bruh compile <program.bru> [--output PATH]";
    let mut path: Option<String> = None;
    let mut out_path: Option<String> = None;
    let mut i = 0;
    while i < args.len() {
        if args[i] == "--output" {
            if i + 1 >= args.len() {
                eprintln!("{}", usage);
                exit(2);
            }
            if out_path.is_some() {
                eprintln!("Error: --output given more than once");
                eprintln!("{}", usage);
                exit(2);
            }
            out_path = Some(args[i + 1].clone());
            i += 2;
        } else if args[i].starts_with("--") {
            eprintln!("Error: unknown flag {}", args[i]);
            eprintln!("{}", usage);
            exit(2);
        } else if path.is_none() {
            path = Some(args[i].clone());
            i += 1;
        } else {
            eprintln!("Error: unexpected argument {}", args[i]);
            eprintln!("{}", usage);
            exit(2);
        }
    }
    let path = match path {
        Some(p) => p,
        None => {
            eprintln!("{}", usage);
            exit(2);
        }
    };
    let text = match fs::read_to_string(&path) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("Error: cannot read {}: {}", path, e);
            exit(2);
        }
    };
    // Embed the source as one bruh string literal. CRLF input is
    // normalized to LF so the literal stays on a single driver line.
    let mut esc = String::new();
    for c in text.chars() {
        match c {
            '\\' => esc.push_str("\\\\"),
            '"' => esc.push_str("\\\""),
            '\n' => esc.push_str("\\n"),
            '\r' => {}
            _ => esc.push(c),
        }
    }
    let driver = format!(
        "{}\n{}\nprint(bru_compile(\"{}\"))\n",
        BRUH0_SRC, COMPILE0_SRC, esc
    );
    let toks = match tokenize(&driver) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("Error: embedded toolchain failed to tokenize: {}", e);
            exit(1);
        }
    };
    let stmts = match Parser::new(toks).parse_program() {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Error: embedded toolchain failed to parse: {}", e);
            exit(1);
        }
    };
    // Run on the VM tier with print capture, so the IR never leaks to
    // stdout until this function decides where it goes.
    let mut vm = vm::Vm::new(None);
    vm.set_capture_prints();
    if let Err(err) = vm.run_program(&stmts) {
        eprintln!("Error: {}", err);
        exit(1);
    }
    // The driver prints exactly one line: the IR, or a compile-error
    // string. An empty program compiles to empty IR.
    let prints = vm.prints_since(0);
    let ir = prints.last().cloned().unwrap_or_default();
    if ir.starts_with("compile error:") {
        eprintln!("{}", ir);
        exit(1);
    }
    match out_path {
        Some(p) => match fs::write(&p, ir + "\n") {
            Ok(_) => exit(0),
            Err(e) => {
                eprintln!("Error: cannot write {}: {}", p, e);
                exit(2);
            }
        },
        None => {
            println!("{}", ir);
            exit(0);
        }
    }
}

// ---------------------------------------------------------------------------
// run: native application entry point (queue 20)
// ---------------------------------------------------------------------------

// 'bruh run <program.bru> [--goal NAME] [--grant NAME]...' executes a
// .bru application on the VM tier with no Python and no JSON wire
// protocol: the program's own prints stream straight to stdout, and an
// optional --goal NAME runs one declared goal afterwards, printing the
// goal's result line exactly like the host's `repl run --goal` does.
//
// --grant feeds the AU-1 capability registry (the same six names the
// host's default_registry exposes); the program still cannot grant
// itself anything - ungranted capability declarations fail exactly as
// they do in the agent loop. Documented divergences from the host
// `repl run`: error text uses the native CLI's "Error:" prefix and
// exit codes follow this CLI's convention (1 runtime error, 2 usage or
// file errors) instead of the host's lowercase "error:" plus return 1.
fn run_app(args: &[String]) -> ! {
    let usage = "usage: bruh run <program.bru> [--goal NAME] [--grant NAME]...";
    let mut path: Option<String> = None;
    let mut goal: Option<String> = None;
    let mut grants: Vec<String> = Vec::new();
    let mut i = 0;
    while i < args.len() {
        if args[i] == "--goal" {
            if goal.is_some() || i + 1 >= args.len() || args[i + 1].starts_with("--") {
                eprintln!("{}", usage);
                exit(2);
            }
            goal = Some(args[i + 1].clone());
            i += 2;
        } else if args[i] == "--grant" {
            if i + 1 >= args.len() || args[i + 1].starts_with("--") {
                eprintln!("run: --grant requires a capability name");
                exit(2);
            }
            let name = &args[i + 1];
            if !agent::CAP_NAMES.contains(&name.as_str()) {
                eprintln!("run: unknown capability '{}'", name);
                exit(2);
            }
            if !grants.iter().any(|g| g == name) {
                grants.push(name.clone());
            }
            i += 2;
        } else if path.is_none() {
            path = Some(args[i].clone());
            i += 1;
        } else {
            eprintln!("{}", usage);
            exit(2);
        }
    }
    let path = match path {
        Some(p) => p,
        None => {
            eprintln!("{}", usage);
            exit(2);
        }
    };
    let src = match fs::read_to_string(&path) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Error: cannot read {}: {}", path, e);
            exit(2);
        }
    };
    let toks = match tokenize(&src) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("Error: {}", e);
            exit(1);
        }
    };
    let stmts = match Parser::new(toks).parse_program() {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Error: {}", e);
            exit(1);
        }
    };
    // Prints are not captured: an application talks to its user
    // directly, the way the host's run_file lets program output flow.
    let mut vm = vm::Vm::new(None);
    vm.set_capabilities(grants);
    // Host parity: repl.run_file re-bases the interpreter's base_dir
    // onto the program file's directory, so `use` paths resolve
    // against the application's own directory, not the process cwd.
    let base_dir = std::path::Path::new(&path)
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| std::path::PathBuf::from("."));
    vm.set_base_dir(base_dir);
    if let Err(err) = vm.run_program(&stmts) {
        eprintln!("Error: {}", err);
        exit(1);
    }
    if let Some(name) = goal {
        match vm.run_goal(&name) {
            Ok(value) => {
                let result = match &value {
                    Value::Str(s) => s.clone(),
                    other => stringify(other),
                };
                println!("{}", result);
            }
            Err(err) => {
                eprintln!("Error: {}", err);
                exit(1);
            }
        }
    }
    exit(0)
}

// ---------------------------------------------------------------------------
// main
// ---------------------------------------------------------------------------

fn main() {
    // Flags first (order-independent), then exactly one program path.
    // Default execution stays the AST engine (IR-1 debug tier); --vm
    // selects the bytecode VM (IR-2), --budget N enables VM-enforced
    // instruction budgets (native-only; the host has no budget), and
    // --snapshot-out/--snapshot-each turn on VM IR-3 snapshots.
    let usage = "usage: bruh [--vm] [--budget N] [--snapshot-out PATH] [--snapshot-each N] <program.bru> \
                 | bruh run <program.bru> [--goal NAME] [--grant NAME]... \
                 | bruh compile <program.bru> [--output PATH]";
    let mut use_vm = false;
    let mut budget: Option<u64> = None;
    let mut snap_out: Option<String> = None;
    let mut snap_each: Option<u64> = None;
    let mut rest: Vec<String> = Vec::new();
    let raw: Vec<String> = env::args().skip(1).collect();
    // 'bruh inspect <snapshots.jsonl> [--seq N | --all]' reads IR-3
    // snapshot files written by the VM tier; it never executes bruh code.
    if raw.first().map(|s| s == "inspect").unwrap_or(false) {
        run_inspect(&raw[1..]);
    }
    // 'bruh verify <program.bru> <snapshots.jsonl>' replays a program with
    // the recorded cadence and compares sampled state and terminal evidence.
    if raw.first().map(|s| s == "verify").unwrap_or(false) {
        run_verify(&raw[1..]);
    }
    // 'bruh agent [--grant NAME]...' speaks the host agent protocol
    // (repl.py agent_mode) over stdin/stdout: one JSON request per
    // line, one JSON payload per line, with the VM as the execution
    // tier and an embedder-owned capability registry (AU-1).
    if raw.first().map(|s| s == "agent").unwrap_or(false) {
        agent::run_agent(&raw[1..]);
    }
    // 'bruh run <program.bru> [--goal NAME] [--grant NAME]...' executes
    // a .bru application on the VM tier (queue 20): prints go straight
    // to stdout and an optional goal runs afterwards.
    if raw.first().map(|s| s == "run").unwrap_or(false) {
        run_app(&raw[1..]);
    }
    // 'bruh compile <program.bru> [--output PATH]' compiles a bruh
    // source file with the embedded stage-two compiler (queue 18) and
    // writes the IR to stdout or to PATH. Compile errors exit 1;
    // usage and file errors exit 2. This never runs the program.
    if raw.first().map(|s| s == "compile").unwrap_or(false) {
        run_compile(&raw[1..]);
    }
    let mut i = 0;
    while i < raw.len() {
        if raw[i] == "--vm" {
            use_vm = true;
        } else if raw[i] == "--budget" {
            if i + 1 >= raw.len() {
                eprintln!("{}", usage);
                exit(2);
            }
            match raw[i + 1].parse::<u64>() {
                Ok(n) => budget = Some(n),
                Err(_) => {
                    eprintln!("Error: --budget wants a non-negative integer");
                    exit(2);
                }
            }
            i += 1;
        } else if raw[i] == "--snapshot-out" {
            if i + 1 >= raw.len() {
                eprintln!("{}", usage);
                exit(2);
            }
            snap_out = Some(raw[i + 1].clone());
            i += 1;
        } else if raw[i] == "--snapshot-each" {
            if i + 1 >= raw.len() {
                eprintln!("{}", usage);
                exit(2);
            }
            match raw[i + 1].parse::<u64>() {
                Ok(n) if n > 0 => snap_each = Some(n),
                _ => {
                    eprintln!("Error: --snapshot-each wants a positive integer");
                    exit(2);
                }
            }
            i += 1;
        } else {
            rest.push(raw[i].clone());
        }
        i += 1;
    }
    // Snapshots are a VM-tier feature (IR-3); the AST tier has no
    // instruction stream to record.
    if budget.is_some() && !use_vm {
        eprintln!("Error: --budget requires --vm");
        exit(2);
    }
    if snap_each.is_some() && snap_out.is_none() {
        eprintln!("Error: --snapshot-each requires --snapshot-out");
        exit(2);
    }
    if (snap_out.is_some() || snap_each.is_some()) && !use_vm {
        eprintln!("Error: --snapshot-out/--snapshot-each require --vm");
        exit(2);
    }
    if rest.len() != 1 {
        eprintln!("{}", usage);
        exit(2);
    }
    let src = match fs::read_to_string(&rest[0]) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Error: cannot read {}: {}", rest[0], e);
            exit(2);
        }
    };
    let toks = match tokenize(&src) {
        Ok(t) => t,
        Err(e) => {
            eprintln!("Error: {}", e);
            exit(1);
        }
    };
    let stmts = match Parser::new(toks).parse_program() {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Error: {}", e);
            exit(1);
        }
    };
    // Host errors stringify as "line N: <message>" (BruhError carries a
    // line), and RuntimeError's Display mirrors that, so the differential
    // harness compares error text byte-for-byte.
    if use_vm {
        let mut engine = vm::Vm::new(budget);
        if let Some(path) = &snap_out {
            match fs::File::create(path) {
                Ok(file) => engine.set_snapshots(BufWriter::new(file), snap_each.unwrap_or(1)),
                Err(e) => {
                    eprintln!("Error: cannot write {}: {}", path, e);
                    exit(2);
                }
            }
        }
        if let Err(err) = engine.run_program(&stmts) {
            eprintln!("Error: {}", err);
            exit(1);
        }
        exit(0);
    }
    let mut engine = Engine::new();
    if let Err(err) = engine.run_program(&stmts) {
        eprintln!("Error: {}", err);
        exit(1);
    }
    exit(0);
}