// Native bootstrap runtime for bruh (queue 15).
//
// Runs basic .bru programs with no Python involved at runtime. This is
// the AST-walking stage the spec permits for debug parity (see
// docs/native-spec.md, IR-1); the bytecode VM (IR-2) with VM-enforced
// budgets and snapshots is the next stage.
//
// Semantics follow the Python reference implementation (the oracle):
//   - VR-1: tagged values, never shape-dispatched (VR-2). Maps are
//     insertion-ordered (key, value) pairs with string keys only.
//   - EX-1: truthiness matches the host: falsy is null, false, 0, 0.0,
//     "", [], {}.
//   - EX-2: errors carry a message and a line; a failure is never
//     swallowed - the process exits non-zero.
//   - EX-3: operands evaluate left to right, once each.
//   - EX-5: "==" is structural; numbers compare across int/float.
//
// Known limits (recorded, not inherited - spec section 6): no
// user-defined functions, control flow, or assignment yet; float edge
// formatting (exponent notation) may diverge from the host's repr.

use std::env;
use std::fs;
use std::process::exit;

// ---------------------------------------------------------------------------
// Values (VR-1)
// ---------------------------------------------------------------------------

#[derive(Clone, Debug)]
enum Value {
    Null,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(String),
    List(Vec<Value>),
    Map(Vec<(String, Value)>), // insertion order preserved (VR-3a)
}

fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "null",
        Value::Bool(_) => "bool",
        Value::Int(_) | Value::Float(_) => "number",
        Value::Str(_) => "string",
        Value::List(_) => "list",
        Value::Map(_) => "map",
    }
}

fn as_number(v: &Value) -> Option<f64> {
    match v {
        Value::Int(i) => Some(*i as f64),
        Value::Float(f) => Some(*f),
        _ => None,
    }
}

fn is_number(v: &Value) -> bool {
    matches!(v, Value::Int(_) | Value::Float(_))
}

// EX-1: falsy is exactly null, false, 0, 0.0, "", [], {}.
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Int(i) => *i != 0,
        Value::Float(f) => *f != 0.0,
        Value::Str(s) => !s.is_empty(),
        Value::List(l) => !l.is_empty(),
        Value::Map(m) => !m.is_empty(),
    }
}

// stringify mirrors the host's Interpreter.stringify:
// null/true/false, integral floats as integers, lists "[a, b]",
// maps "{k: v}" in insertion order, bare strings.
fn stringify(v: &Value) -> String {
    match v {
        Value::Null => "null".to_string(),
        Value::Bool(b) => if *b { "true" } else { "false" }.to_string(),
        Value::Int(i) => format!("{}", i),
        Value::Float(f) => {
            if f.is_finite() && f.fract() == 0.0 && f.abs() < 9.2e18 {
                format!("{}", *f as i64)
            } else {
                format!("{}", f)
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
    }
}

// EX-5: structural equality. Numbers compare across int/float.
fn eq_values(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Null, Value::Null) => true,
        (Value::Bool(x), Value::Bool(y)) => x == y,
        (x, y) if is_number(x) && is_number(y) => {
            let (xf, yf) = (as_number(x).unwrap(), as_number(y).unwrap());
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
        _ => false,
    }
}

// ---------------------------------------------------------------------------
// Lexer
// ---------------------------------------------------------------------------

#[derive(Clone, Debug, PartialEq)]
enum Tok {
    Num(f64, bool), // value, is_int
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
            let val: f64 = if is_float {
                text.parse().map_err(|_| format!("line {}: bad number {}", line, text))?
            } else {
                text.parse().map_err(|_| format!("line {}: bad number {}", line, text))?
            };
            out.push(Tok::Num(val, !is_float));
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

#[derive(Debug)]
enum Expr {
    Num(f64, bool),
    Str(String),
    Bool(bool),
    Null,
    Var(String),
    List(Vec<Expr>),
    Map(Vec<(String, Expr)>),
    Un(String, Box<Expr>),
    Bin(String, Box<Expr>, Box<Expr>),
    Index(Box<Expr>, Box<Expr>),
    Call(String, Vec<Expr>),
}

#[derive(Debug)]
enum Stmt {
    Let(String, Expr),
    Try(Vec<Stmt>, Vec<Stmt>),
    Expr(Expr),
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
            let name = match self.advance() {
                Tok::Name(n) => n,
                other => return Err(format!("line {}: expected name after let, got {:?}", self.line(), other)),
            };
            self.expect_op("=")?;
            let expr = self.parse_expression()?;
            return Ok(Stmt::Let(name, expr));
        }
        if self.at_kw("try") {
            self.advance();
            let body = self.parse_block()?;
            self.skip_newlines();
            let mut fallback = Vec::new();
            if self.at_kw("fallback") {
                self.advance();
                if *self.peek() == Tok::LBrace {
                    fallback = self.parse_block()?;
                } else {
                    let e = self.parse_expression()?;
                    fallback.push(Stmt::Expr(e));
                }
            }
            return Ok(Stmt::Try(body, fallback));
        }
        if self.at_kw("fn") || self.at_kw("if") || self.at_kw("while") || self.at_kw("for")
            || self.at_kw("return") || self.at_kw("break") || self.at_kw("continue")
            || self.at_kw("use") || self.at_kw("agent") || self.at_kw("goal")
            || self.at_kw("intent") || self.at_kw("capability")
        {
            return Err(format!(
                "line {}: the '{}' statement is not in the queue-15 bootstrap subset yet",
                self.line(),
                self.peek_line_kw()
            ));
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
            let line = self.line();
            self.advance();
            let right = self.parse_and()?;
            left = Expr::Bin("or".into(), Box::new(left), Box::new(right));
            let _ = line;
        }
        Ok(left)
    }

    fn parse_and(&mut self) -> Result<Expr, PErr> {
        let mut left = self.parse_not()?;
        while self.at_kw("and") {
            self.advance();
            let right = self.parse_not()?;
            left = Expr::Bin("and".into(), Box::new(left), Box::new(right));
        }
        Ok(left)
    }

    fn parse_not(&mut self) -> Result<Expr, PErr> {
        if self.at_kw("not") {
            self.advance();
            let inner = self.parse_not()?;
            return Ok(Expr::Un("not".into(), Box::new(inner)));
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
            self.advance();
            let right = self.parse_add()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right));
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
            self.advance();
            let right = self.parse_mul()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right));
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
            self.advance();
            let right = self.parse_unary()?;
            left = Expr::Bin(op, Box::new(left), Box::new(right));
        }
        Ok(left)
    }

    fn parse_unary(&mut self) -> Result<Expr, PErr> {
        if self.at_op("-") {
            self.advance();
            let inner = self.parse_unary()?;
            return Ok(Expr::Un("-".into(), Box::new(inner)));
        }
        self.parse_postfix()
    }

    fn parse_postfix(&mut self) -> Result<Expr, PErr> {
        let mut node = self.parse_atom()?;
        loop {
            if *self.peek() == Tok::LBracket {
                self.advance();
                self.skip_newlines();
                let idx = self.parse_expression()?;
                self.skip_newlines();
                self.expect_op("]")?;
                node = Expr::Index(Box::new(node), Box::new(idx));
            } else {
                break;
            }
        }
        Ok(node)
    }

    fn parse_atom(&mut self) -> Result<Expr, PErr> {
        match self.peek().clone() {
            Tok::Num(v, is_int) => {
                self.advance();
                Ok(Expr::Num(v, is_int))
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
                    Ok(Expr::Call(n, args))
                } else {
                    Ok(Expr::Var(n))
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
                    let key = match self.advance() {
                        Tok::Str(s) => s,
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
// Evaluator (tree-walking; scopes are a stack of name bindings)
// ---------------------------------------------------------------------------

#[derive(Debug)]
struct RuntimeError {
    msg: String,
    line: usize,
}

impl RuntimeError {
    fn new(msg: impl Into<String>, line: usize) -> Self {
        RuntimeError { msg: msg.into(), line }
    }
}

struct Engine {
    scopes: Vec<Vec<(String, Value)>>,
}

impl Engine {
    fn new() -> Self {
        Engine { scopes: vec![Vec::new()] }
    }

    fn define(&mut self, name: &str, value: Value) {
        self.scopes.last_mut().unwrap().push((name.to_string(), value));
    }

    fn lookup(&self, name: &str) -> Option<Value> {
        for scope in self.scopes.iter().rev() {
            if let Some((_, v)) = scope.iter().rev().find(|(n, _)| n == name) {
                return Some(v.clone());
            }
        }
        None
    }

    fn run_program(&mut self, stmts: &[Stmt]) -> Result<(), RuntimeError> {
        for st in stmts {
            self.exec_stmt(st)?;
        }
        Ok(())
    }

    fn exec_stmt(&mut self, st: &Stmt) -> Result<(), RuntimeError> {
        match st {
            Stmt::Let(name, expr) => {
                let line = 0;
                let v = self.eval(expr, line)?;
                self.define(name, v);
                Ok(())
            }
            Stmt::Expr(expr) => {
                self.eval(expr, 0)?;
                Ok(())
            }
            Stmt::Try(body, fallback) => match self.exec_block(body) {
                Ok(_) => Ok(()),
                Err(_) => self.exec_block(fallback),
            },
        }
    }

    fn exec_block(&mut self, stmts: &[Stmt]) -> Result<(), RuntimeError> {
        self.scopes.push(Vec::new());
        let result = self.run_program(stmts);
        self.scopes.pop();
        result
    }

    fn eval(&mut self, expr: &Expr, line: usize) -> Result<Value, RuntimeError> {
        match expr {
            Expr::Num(v, is_int) => {
                if *is_int {
                    Ok(Value::Int(*v as i64))
                } else {
                    Ok(Value::Float(*v))
                }
            }
            Expr::Str(s) => Ok(Value::Str(s.clone())),
            Expr::Bool(b) => Ok(Value::Bool(*b)),
            Expr::Null => Ok(Value::Null),
            Expr::Var(name) => self
                .lookup(name)
                .ok_or_else(|| RuntimeError::new(format!("undefined variable {:?}", name), line)),
            Expr::List(items) => {
                // EX-3: left to right, once each.
                let mut out = Vec::new();
                for it in items {
                    out.push(self.eval(it, line)?);
                }
                Ok(Value::List(out))
            }
            Expr::Map(pairs) => {
                let mut out = Vec::new();
                for (k, v) in pairs {
                    out.push((k.clone(), self.eval(v, line)?));
                }
                Ok(Value::Map(out))
            }
            Expr::Un(op, inner) => {
                let v = self.eval(inner, line)?;
                if op == "-" {
                    match as_number(&v) {
                        Some(n) => Ok(match v {
                            Value::Int(_) => Value::Int(-(n as i64)),
                            _ => Value::Float(-n),
                        }),
                        None => Err(RuntimeError::new(
                            format!("unary '-' expects a number, got {}", stringify(&v)),
                            line,
                        )),
                    }
                } else {
                    Ok(Value::Bool(!truthy(&v)))
                }
            }
            Expr::Bin(op, l, r) => self.eval_bin(op, l, r, line),
            Expr::Index(obj, idx) => {
                let o = self.eval(obj, line)?;
                let i = self.eval(idx, line)?;
                match (&o, &i) {
                    (Value::List(items), Value::Int(n)) => {
                        if *n < 0 || *n as usize >= items.len() {
                            Err(RuntimeError::new("index out of range", line))
                        } else {
                            Ok(items[*n as usize].clone())
                        }
                    }
                    (Value::Map(pairs), Value::Str(k)) => pairs
                        .iter()
                        .find(|(key, _)| key == k)
                        .map(|(_, v)| v.clone())
                        .ok_or_else(|| {
                            RuntimeError::new(format!("map has no key {:?}", k), line)
                        }),
                    _ => Err(RuntimeError::new(
                        format!("cannot index {} with {}", type_name(&o), type_name(&i)),
                        line,
                    )),
                }
            }
            Expr::Call(name, args) => self.eval_call(name, args, line),
        }
    }

    fn eval_bin(&mut self, op: &str, le: &Expr, re: &Expr, line: usize) -> Result<Value, RuntimeError> {
        if op == "and" {
            let left = self.eval(le, line)?;
            return if truthy(&left) {
                self.eval(re, line)
            } else {
                Ok(left)
            };
        }
        if op == "or" {
            let left = self.eval(le, line)?;
            return if truthy(&left) {
                Ok(left)
            } else {
                self.eval(re, line)
            };
        }
        let left = self.eval(le, line)?;
        let right = self.eval(re, line)?;

        if op == "==" {
            return Ok(Value::Bool(eq_values(&left, &right)));
        }
        if op == "!=" {
            return Ok(Value::Bool(!eq_values(&left, &right)));
        }
        if op == "<" || op == "<=" || op == ">" || op == ">=" {
            match (&left, &right) {
                (Value::Str(_), Value::Str(_)) => {}
                (x, y) if is_number(x) && is_number(y) => {}
                _ => {
                    return Err(RuntimeError::new(
                        format!(
                            "comparison {:?} needs two numbers or two strings, got {} and {}",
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
                return Ok(arith(&left, &right, "+", line)?);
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
                    format!("operator {:?} expects numbers, got {}", op, stringify(bad)),
                    line,
                ));
            }
            return arith(&left, &right, op, line);
        }
        Err(RuntimeError::new(format!("unknown operator {:?}", op), line))
    }

    fn eval_call(&mut self, name: &str, args: &[Expr], line: usize) -> Result<Value, RuntimeError> {
        let mut vals = Vec::new();
        for a in args {
            vals.push(self.eval(a, line)?);
        }
        match name {
            "print" => {
                if vals.len() != 1 {
                    return Err(RuntimeError::new("print() expects 1 argument", line));
                }
                let text = stringify(&vals[0]);
                println!("{}", text);
                Ok(Value::Null)
            }
            "str" => {
                if vals.len() != 1 {
                    return Err(RuntimeError::new("str() expects 1 argument", line));
                }
                Ok(Value::Str(stringify(&vals[0])))
            }
            "len" => {
                if vals.len() != 1 {
                    return Err(RuntimeError::new("len() expects 1 argument", line));
                }
                match &vals[0] {
                    Value::Str(s) => Ok(Value::Int(s.chars().count() as i64)),
                    Value::List(l) => Ok(Value::Int(l.len() as i64)),
                    other => Err(RuntimeError::new(
                        format!("len() expects string or list, got {}", type_name(other)),
                        line,
                    )),
                }
            }
            "num" => {
                if vals.len() != 1 {
                    return Err(RuntimeError::new("num() expects 1 argument", line));
                }
                match &vals[0] {
                    Value::Int(_) | Value::Float(_) => Ok(vals[0].clone()),
                    Value::Str(s) => {
                        if let Ok(i) = s.trim().parse::<i64>() {
                            return Ok(Value::Int(i));
                        }
                        if let Ok(f) = s.trim().parse::<f64>() {
                            return Ok(Value::Float(f));
                        }
                        Err(RuntimeError::new(format!("num(): cannot parse {:?}", s), line))
                    }
                    other => Err(RuntimeError::new(
                        format!("num(): cannot parse {:?}", stringify(other)),
                        line,
                    )),
                }
            }
            other => Err(RuntimeError::new(format!("unknown function {:?}", other), line)),
        }
    }
}

fn left_lt(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Str(x), Value::Str(y)) => x < y,
        (x, y) if is_number(x) && is_number(y) => as_number(x).unwrap() < as_number(y).unwrap(),
        _ => false,
    }
}

fn left_gt(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Str(x), Value::Str(y)) => x > y,
        (x, y) if is_number(x) && is_number(y) => as_number(x).unwrap() > as_number(y).unwrap(),
        _ => false,
    }
}

// Int arithmetic stays integral; any float operand promotes to float.
// "/" is always float. "%" follows Python's floor-mod (sign of divisor).
fn arith(left: &Value, right: &Value, op: &str, line: usize) -> Result<Value, RuntimeError> {
    let lf = as_number(left).unwrap();
    let rf = as_number(right).unwrap();
    let both_int = matches!(left, Value::Int(_)) && matches!(right, Value::Int(_));
    if op == "/" {
        if rf == 0.0 {
            return Err(RuntimeError::new("division by zero", line));
        }
        return Ok(Value::Float(lf / rf));
    }
    if op == "%" {
        if rf == 0.0 {
            return Err(RuntimeError::new("division by zero", line));
        }
        let r = lf % rf;
        let r = if r != 0.0 && ((r < 0.0) != (rf < 0.0)) {
            r + rf
        } else {
            r
        };
        if both_int {
            return Ok(Value::Int(r as i64));
        }
        return Ok(Value::Float(r));
    }
    let v = match op {
        "+" => lf + rf,
        "-" => lf - rf,
        "*" => lf * rf,
        other => return Err(RuntimeError::new(format!("unknown operator {:?}", other), line)),
    };
    if both_int {
        Ok(Value::Int(v as i64))
    } else {
        Ok(Value::Float(v))
    }
}

// ---------------------------------------------------------------------------
// main
// ---------------------------------------------------------------------------

fn main() {
    let args: Vec<String> = env::args().skip(1).collect();
    if args.len() != 1 {
        eprintln!("usage: bruh <program.bru>");
        exit(2);
    }
    let src = match fs::read_to_string(&args[0]) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("Error: cannot read {}: {}", args[0], e);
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
    let mut engine = Engine::new();
    if let Err(err) = engine.run_program(&stmts) {
        eprintln!("Error: line {}: {}", err.line, err.msg);
        exit(1);
    }
    exit(0);
}