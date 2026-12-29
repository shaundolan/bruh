// ---------------------------------------------------------------------------
// Bytecode VM (queue 15, IR-2) — docs/native-spec.md section 3.
//
// A stack machine over the same tagged values (VR-1) as the AST engine.
// Operator and builtin semantics are NOT reimplemented here: every
// operator routes through the shared binary_op/unary_op free functions and
// every builtin through the single call_builtin implementation in main.rs,
// so the two execution tiers cannot drift and error text is byte-identical
// (the oracle rule: the Python host + 330 tests + conformance fixtures are
// the behavioral contract).
//
// Instruction inventory (the spec's contract). Deviations from the spec's
// sketch, both documented in CHANGELOG and the roadmap:
//
//   * IndexGet is ONE dynamically-typed instruction rather than the spec's
//     typed list-index / map-key split. Bruh is dynamically typed and the
//     host-exact error text comes from the shared read_index; the spec says
//     "the exact encoding is queue 15's choice".
//   * Tick (budget counter) is RESERVED and never emitted. Execution
//     budgets are enforced by a mandatory per-instruction dispatcher check
//     instead — strictly stronger than a tick instruction (no instruction
//     can escape budget accounting). CheckCapability is likewise defined
//     per the spec but never emitted until capability statements land
//     (queue 17).
//
// Scoping: BlockBegin/BlockEnd push/pop a frame, exactly like the AST
// engine's exec_block. Break/Continue restore every stack to the loop
// context's mark and redirect pc. Errors are caught by try/fallback using a
// call-depth rule (a handler only catches errors raised at its own call
// depth), which reproduces the host's lexical try semantics: an error in a
// callee is caught by the caller's try, and Break/Continue/Return propagate
// through try like host exception classes.
//
// Execution snapshots (IR-3): with --snapshot-out PATH and
// --snapshot-each N the VM writes one JSON object per line capturing
// visible machine state before every Nth instruction dispatch (instruction
// pointer, value stack, variable environments, call/loop/trap stacks,
// budget counters). Snapshots are deterministic: the same program and
// flags produce byte-identical files across runs (the replay contract
// in docs/native-spec.md). Capability grant state is reserved and
// recorded as an empty list until queue 17.
// ---------------------------------------------------------------------------

use std::cell::RefCell;
use std::fs;
use std::fs::File;
use std::io::{BufRead, BufWriter, Cursor, Lines, Write};
use std::mem;
use std::path::{Path, PathBuf};
use std::rc::Rc;

use crate::{
    binary_op, call_builtin, capability_denied_msg, is_builtin_name, py_repr, read_index,
    stringify, truthy, unary_op, write_path, AgentState, BuiltinState, Frame, FnDef, RuntimeError,
    Stmt, Value,
};
use crate::{Expr, Fallback};

// ---------------------------------------------------------------------------
// Instructions (IR-2)
// ---------------------------------------------------------------------------

// Tick/CheckCapability are reserved per the spec and never emitted; the
// dead-code allowance documents that (see header).
#[allow(dead_code)]
#[derive(Clone, Debug)]
enum Instr {
    LoadConst(Value),
    LoadName(String, usize),
    StoreName(String),
    AssignName(String, usize),
    Pop,
    Dup,
    // Arithmetic/comparison ops are type-neutral encodings; the shared
    // binary_op/unary_op implementations decide types at run time (see the
    // header: documented encoding deviation).
    Binary(String, usize),
    Unary(String, usize),
    MakeList(usize),
    MakeMap(Vec<String>, usize),
    // One dynamically-typed instruction (documented deviation).
    IndexGet(usize),
    IndexSetVar(String, usize, usize),
    Call(String, usize, usize),
    MakeFn(usize),
    Return(usize),
    Break(usize),
    Continue(usize),
    Jump(usize),
    JumpIfFalsy(usize),
    JumpIfTruthy(usize),
    BlockBegin,
    BlockEnd,
    WhileBegin(usize, usize),
    WhileEnd,
    ForBegin(String, usize, usize, usize, usize, usize),
    ForStep(usize),
    TryBegin(usize),
    TryEnd,
    // Queue-17 inc 3: agent-state statements. Queue-17 inc 4: the VM
    // enforces the AU-1 two-sided gate - a `capability NAME` statement
    // grants NAME only when the embedder made it available up front
    // (--grant); anything else records the denial and raises the same
    // error the host does.
    DeclareAgent(String),
    DeclareGoal(usize),
    DeclareIntent(String),
    DeclareCapability(String, usize),
    // use: load, parse and run an imported file inline at run time
    // (host interpreter.py exec_use). The imported file's value is
    // discarded, so no Keep/Pop follows; its instructions execute in
    // this dispatch loop (shared budget/stacks/snapshots).
    Use(String, usize),
    // Queue-17 inc 4: last-statement-value propagation for the agent
    // protocol's eval result. ResetLast clears the pending value before
    // each statement; Keep stores the statement's value instead of
    // discarding it. The compiler emits them only in propagating
    // contexts (top level, if/else branches, try fallbacks); function,
    // goal, agent, while, for and try bodies discard values like the host.
    Keep,
    ResetLast,
    // Reserved per the spec; never emitted (see header).
    Tick(usize),
    CheckCapability,
}

// Line of the instruction currently executing, for budget errors. Most
// instructions carry one; the few that do not report line 0 (native-only,
// documented).
fn instr_line(i: &Instr) -> usize {
    match i {
        Instr::LoadName(_, ln)
        | Instr::AssignName(_, ln)
        | Instr::IndexSetVar(_, _, ln)
        | Instr::IndexGet(ln)
        | Instr::Call(_, _, ln)
        | Instr::Return(ln)
        | Instr::Break(ln)
        | Instr::Continue(ln)
        | Instr::Binary(_, ln)
        | Instr::Unary(_, ln)
        | Instr::ForBegin(_, ln, ..)
        | Instr::DeclareCapability(_, ln)
        | Instr::Use(_, ln)
        | Instr::Tick(ln) => *ln,
        _ => 0,
    }
}

// Short spec-facing name of an instruction, for snapshot records. The
// names follow the spec's IR-2 inventory wording (docs/native-spec.md
// section 3), which is the encoding-independent contract.
fn instr_name(i: &Instr) -> &'static str {
    match i {
        Instr::LoadConst(_) => "load-const",
        Instr::LoadName(..) => "load-name",
        Instr::StoreName(_) => "store-name",
        Instr::AssignName(..) => "assign-name",
        Instr::Pop => "pop",
        Instr::Dup => "dup",
        Instr::Binary(..) => "binary",
        Instr::Unary(..) => "unary",
        Instr::MakeList(_) => "make-list",
        Instr::MakeMap(..) => "make-map",
        Instr::IndexGet(_) => "index-get",
        Instr::IndexSetVar(..) => "index-set",
        Instr::Call(..) => "call",
        Instr::MakeFn(_) => "make-fn",
        Instr::Return(_) => "return",
        Instr::Break(_) => "break",
        Instr::Continue(_) => "continue",
        Instr::Jump(_) => "jump",
        Instr::JumpIfFalsy(_) => "jump-if-falsy",
        Instr::JumpIfTruthy(_) => "jump-if-truthy",
        Instr::BlockBegin => "block-begin",
        Instr::BlockEnd => "block-end",
        Instr::WhileBegin(..) => "while-begin",
        Instr::WhileEnd => "while-end",
        Instr::ForBegin(..) => "for-begin",
        Instr::ForStep(_) => "for-step",
        Instr::TryBegin(_) => "try-begin",
        Instr::TryEnd => "try-end",
        Instr::DeclareAgent(_) => "declare-agent",
        Instr::DeclareGoal(_) => "declare-goal",
        Instr::DeclareIntent(_) => "declare-intent",
        Instr::DeclareCapability(..) => "declare-capability",
        Instr::Use(..) => "use",
        Instr::Keep => "keep",
        Instr::ResetLast => "reset-last",
        Instr::Tick(_) => "tick",
        Instr::CheckCapability => "check-capability",
    }
}

// Hand-rolled JSON writers for snapshot records (the crate keeps zero
// dependencies). Strings escape ", \ and control characters; floats
// that are not finite are quoted strings (JSON has no NaN/Infinity).
fn json_escape(s: &str, out: &mut String) {
    out.push('"');
    for ch in s.chars() {
        match ch {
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
}

// Values serialize per VR-3: maps keep insertion order as JSON objects,
// closures are recorded by name (their bytecode is not machine state).
fn json_value(v: &Value, out: &mut String) {
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Int(i) => out.push_str(&i.to_string()),
        Value::Float(f) => {
            if f.is_finite() {
                out.push_str(&format!("{:?}", f));
            } else {
                json_escape(&f.to_string(), out);
            }
        }
        Value::Str(s) => json_escape(s, out),
        Value::List(l) => {
            out.push('[');
            for (n, x) in l.iter().enumerate() {
                if n > 0 {
                    out.push(',');
                }
                json_value(x, out);
            }
            out.push(']');
        }
        Value::Map(m) => {
            out.push('{');
            for (n, (k, x)) in m.iter().enumerate() {
                if n > 0 {
                    out.push(',');
                }
                json_escape(k, out);
                out.push(':');
                json_value(x, out);
            }
            out.push('}');
        }
        Value::Fn(f) => {
            out.push_str("{\"fn\":");
            json_escape(&f.name, out);
            out.push('}');
        }
    }
}

// ---------------------------------------------------------------------------
// Compiled program
// ---------------------------------------------------------------------------

#[derive(Clone, Debug)]
pub struct FnCode {
    instructions: Vec<Instr>,
}

#[derive(Clone)]
struct FnTemplate {
    name: String,
    params: Vec<String>,
    line: usize,
    code: Rc<FnCode>,
}

// ---------------------------------------------------------------------------
// Compiler
//
// Single pass over the statement tree with index-based patching. Function
// bodies are compiled on demand with the shared fn_table: every Stmt::Fn
// (including nested ones) reserves a template slot before its body is
// compiled, and MakeFn(idx) binds a live closure (Value::Fn) that carries
// the captured frames plus a pointer to its bytecode.
// ---------------------------------------------------------------------------

struct Compiler {
    fn_table: Vec<FnTemplate>,
    out: Vec<Instr>,
    // Queue-17 inc 4: true while compiling a statement list whose last
    // statement value must survive as the program's value (host run()
    // semantics). compile_program turns it on; function/goal/agent/
    // while/for bodies and try bodies turn it off for their span.
    propagate: bool,
}

impl Compiler {
    fn new() -> Self {
        Compiler { fn_table: Vec::new(), out: Vec::new(), propagate: false }
    }

    fn emit(&mut self, i: Instr) -> usize {
        self.out.push(i);
        self.out.len() - 1
    }

    // patch() overwrites the instruction recorded at the index returned by
    // emit() (forward and backward jump targets are patched after the body
    // is compiled).
    fn patch(&mut self, idx: usize, i: Instr) {
        self.out[idx] = i;
    }

    fn compile_program(&mut self, stmts: &[Stmt]) {
        // Top-level statements propagate their values (host run()
        // returns the last exec_stmt result).
        self.propagate = true;
        for st in stmts {
            self.compile_stmt(st);
        }
    }

    fn compile_stmt_list(&mut self, stmts: &[Stmt]) {
        for st in stmts {
            if self.propagate {
                // Clear the pending value before every statement so a
                // discarded statement (let, loop, ...) resets it and only
                // the final statement can leave a value behind.
                self.emit(Instr::ResetLast);
            }
            self.compile_stmt(st);
        }
    }

    fn compile_stmt(&mut self, st: &Stmt) {
        match st {
            Stmt::Let(name, expr) => {
                self.compile_expr(expr);
                self.emit(Instr::StoreName(name.clone()));
            }
            Stmt::Assign(name, expr, ln) => {
                self.compile_expr(expr);
                self.emit(Instr::AssignName(name.clone(), *ln));
            }
            Stmt::AssignIndex(name, idx_exprs, expr, ln) => {
                // Evaluation order matches the host/AST engine: all
                // indexes, then the value, then one container lookup and
                // one write.
                for e in idx_exprs {
                    self.compile_expr(e);
                }
                self.compile_expr(expr);
                self.emit(Instr::IndexSetVar(name.clone(), idx_exprs.len(), *ln));
            }
            Stmt::If(cond, then_body, else_body) => {
                self.compile_expr(cond);
                let j = self.emit(Instr::JumpIfFalsy(0));
                self.emit(Instr::BlockBegin);
                self.compile_stmt_list(then_body);
                self.emit(Instr::BlockEnd);
                if let Some(eb) = else_body {
                    let jend = self.emit(Instr::Jump(0));
                    self.patch(j, Instr::JumpIfFalsy(self.out.len()));
                    self.emit(Instr::BlockBegin);
                    self.compile_stmt_list(eb);
                    self.emit(Instr::BlockEnd);
                    self.patch(jend, Instr::Jump(self.out.len()));
                } else {
                    self.patch(j, Instr::JumpIfFalsy(self.out.len()));
                }
            }
            Stmt::While(cond, body) => {
                // while_begin pushes the loop context; the condition sits
                // between WhileBegin and the body, so a continue inside
                // the body redirects to cond_start. break_pc is patched to
                // the instruction after WhileEnd.
                let wb = self.emit(Instr::WhileBegin(0, 0));
                let cond_start = self.out.len();
                self.compile_expr(cond);
                let jf = self.emit(Instr::JumpIfFalsy(0));
                self.emit(Instr::BlockBegin);
                // Loop bodies discard values (host exec_while/exec_for
                // return nothing), so propagation is off inside them.
                let saved_prop = mem::replace(&mut self.propagate, false);
                self.compile_stmt_list(body);
                self.propagate = saved_prop;
                self.emit(Instr::BlockEnd);
                self.emit(Instr::Jump(cond_start));
                self.patch(jf, Instr::JumpIfFalsy(self.out.len()));
                self.emit(Instr::WhileEnd);
                self.patch(wb, Instr::WhileBegin(self.out.len(), cond_start));
            }
            Stmt::For(name, iter_expr, body, ln) => {
                // The iterable is evaluated once (ForBegin pops it); the
                // body frame is pushed by BlockBegin inside body_pc, so the
                // loop variable defined by ForBegin/ForStep lives in the
                // enclosing frame, exactly like the AST engine.
                self.compile_expr(iter_expr);
                let fb = self.emit(Instr::ForBegin(name.clone(), *ln, 0, 0, 0, 0));
                let body_pc = self.out.len();
                self.emit(Instr::BlockBegin);
                // Loop bodies discard values, like while.
                let saved_prop = mem::replace(&mut self.propagate, false);
                self.compile_stmt_list(body);
                self.propagate = saved_prop;
                self.emit(Instr::BlockEnd);
                let fs = self.emit(Instr::ForStep(body_pc));
                let end = self.out.len();
                self.patch(
                    fb,
                    Instr::ForBegin(
                        name.clone(),
                        *ln,
                        body_pc,
                        end,     // break_pc: instruction after ForStep
                        fs,      // continue_pc: the ForStep itself
                        end,     // end_pc: empty-list skip target
                    ),
                );
            }
            Stmt::Fn(name, params, body, ln) => {
                // Reserve the template slot BEFORE compiling the body so
                // nested functions compiled during the body get stable
                // indices in the shared table.
                let idx = self.fn_table.len();
                self.fn_table.push(FnTemplate {
                    name: name.clone(),
                    params: params.clone(),
                    line: *ln,
                    code: Rc::new(FnCode { instructions: Vec::new() }),
                });
                // Compile the body into a fresh instruction stream while
                // keeping the same fn_table (nested templates must land in
                // the shared table).
                let saved_out = mem::replace(&mut self.out, Vec::new());
                // Function bodies discard values (host exec_fn carries
                // out only a ReturnSignal), so propagation is off here.
                let saved_prop = mem::replace(&mut self.propagate, false);
                self.compile_stmt_list(body);
                self.propagate = saved_prop;
                let body_code = Rc::new(FnCode { instructions: mem::replace(&mut self.out, saved_out) });
                self.fn_table[idx].code = body_code;
                self.emit(Instr::MakeFn(idx));
                self.emit(Instr::StoreName(name.clone()));
            }
            Stmt::Return(expr, ln) => {
                match expr {
                    Some(e) => {
                        self.compile_expr(e);
                    }
                    None => {
                        self.emit(Instr::LoadConst(Value::Null));
                    }
                }
                self.emit(Instr::Return(*ln));
            }
            Stmt::Break(ln) => {
                self.emit(Instr::Break(*ln));
            }
            Stmt::Continue(ln) => {
                self.emit(Instr::Continue(*ln));
            }
            Stmt::Try(body, fallback) => {
                let tb = self.emit(Instr::TryBegin(0));
                self.emit(Instr::BlockBegin);
                // The host's exec_try returns None on success even when
                // the body's last statement has a value, so the body
                // never propagates; the fallback (taken only on error)
                // supplies the statement's value and inherits the
                // surrounding propagation context.
                let saved_prop = mem::replace(&mut self.propagate, false);
                self.compile_stmt_list(body);
                self.propagate = saved_prop;
                self.emit(Instr::BlockEnd);
                self.emit(Instr::TryEnd);
                let jend = self.emit(Instr::Jump(0));
                let handler = self.out.len();
                self.patch(tb, Instr::TryBegin(handler));
                self.emit(Instr::BlockBegin);
                match fallback {
                    Fallback::Block(stmts) => self.compile_stmt_list(stmts),
                    Fallback::Expr(e) => {
                        self.compile_expr(e);
                        if self.propagate {
                            self.emit(Instr::Keep);
                        } else {
                            self.emit(Instr::Pop);
                        }
                    }
                }
                self.emit(Instr::BlockEnd);
                self.patch(jend, Instr::Jump(self.out.len()));
            }
            Stmt::Expr(expr) => {
                self.compile_expr(expr);
                if self.propagate {
                    self.emit(Instr::Keep);
                } else {
                    self.emit(Instr::Pop);
                }
            }
            Stmt::Agent(name, body, _ln) => {
                // Host exec_agent opens no new scope: register the name,
                // then run the body inline so declarations, assignments
                // and control-flow results (return/break/continue) all
                // behave exactly as on the host.
                self.emit(Instr::DeclareAgent(name.clone()));
                // Agent bodies discard values (host exec_agent returns
                // nothing), so propagation is off inside them.
                let saved_prop = mem::replace(&mut self.propagate, false);
                self.compile_stmt_list(body);
                self.propagate = saved_prop;
            }
            Stmt::Goal(name, body, ln) => {
                // Same template-slot pattern as Stmt::Fn, but goals are
                // stored in the goal registry only: zero parameters, never
                // callable, never in declared_fns (host stores them in a
                // non-callable dict slot, replace-by-name).
                let idx = self.fn_table.len();
                self.fn_table.push(FnTemplate {
                    name: name.clone(),
                    params: Vec::new(),
                    line: *ln,
                    code: Rc::new(FnCode { instructions: Vec::new() }),
                });
                let saved_out = mem::replace(&mut self.out, Vec::new());
                // Goal bodies discard values, exactly like function bodies.
                let saved_prop = mem::replace(&mut self.propagate, false);
                self.compile_stmt_list(body);
                self.propagate = saved_prop;
                let body_code = Rc::new(FnCode { instructions: mem::replace(&mut self.out, saved_out) });
                self.fn_table[idx].code = body_code;
                self.emit(Instr::DeclareGoal(idx));
            }
            Stmt::Intent(text, _ln) => {
                self.emit(Instr::DeclareIntent(text.clone()));
            }
            Stmt::Capability(name, ln) => {
                // AU-1: the denial is audited first, then raised.
                self.emit(Instr::DeclareCapability(name.clone(), *ln));
            }
            Stmt::Use(path, ln) => {
                // use: the imported file is loaded, parsed and compiled
                // at RUN time (Vm::exec_use) and executed inline. No
                // Keep/Pop: the host's exec_use returns None, so the
                // imported program's value is discarded. The enclosing
                // list's ResetLast (propagating contexts) has already
                // cleared any pending value, so a trailing `use` leaves
                // Null behind, like the host.
                self.emit(Instr::Use(path.clone(), *ln));
            }
        }
    }

    fn compile_expr(&mut self, e: &Expr) {
        match e {
            Expr::Num(v, exact) => {
                let val = match exact {
                    Some(b) => Value::Int(b.clone()),
                    None => Value::Float(*v),
                };
                self.emit(Instr::LoadConst(val));
            }
            Expr::Str(s) => {
                self.emit(Instr::LoadConst(Value::Str(s.clone())));
            }
            Expr::Bool(b) => {
                self.emit(Instr::LoadConst(Value::Bool(*b)));
            }
            Expr::Null => {
                self.emit(Instr::LoadConst(Value::Null));
            }
            Expr::Var(name, ln) => {
                self.emit(Instr::LoadName(name.clone(), *ln));
            }
            Expr::List(items) => {
                for it in items {
                    self.compile_expr(it);
                }
                self.emit(Instr::MakeList(items.len()));
            }
            Expr::Map(pairs) => {
                for (_, v) in pairs {
                    self.compile_expr(v);
                }
                let keys = pairs.iter().map(|(k, _)| k.clone()).collect();
                self.emit(Instr::MakeMap(keys, pairs.len()));
            }
            Expr::Un(op, inner, ln) => {
                self.compile_expr(inner);
                self.emit(Instr::Unary(op.clone(), *ln));
            }
            Expr::Bin(op, l, r, ln) => {
                if op == "and" || op == "or" {
                    // Short-circuit returning the operand itself (host
                    // semantics): dup the left value, jump past the right
                    // evaluation when the decision is made, else pop and
                    // evaluate the right side.
                    self.compile_expr(l);
                    self.emit(Instr::Dup);
                    let j = if op == "and" {
                        self.emit(Instr::JumpIfFalsy(0))
                    } else {
                        self.emit(Instr::JumpIfTruthy(0))
                    };
                    self.emit(Instr::Pop);
                    self.compile_expr(r);
                    let end = self.out.len();
                    if op == "and" {
                        self.patch(j, Instr::JumpIfFalsy(end));
                    } else {
                        self.patch(j, Instr::JumpIfTruthy(end));
                    }
                } else {
                    self.compile_expr(l);
                    self.compile_expr(r);
                    self.emit(Instr::Binary(op.clone(), *ln));
                }
            }
            Expr::Index(obj, idx, ln) => {
                self.compile_expr(obj);
                self.compile_expr(idx);
                self.emit(Instr::IndexGet(*ln));
            }
            Expr::Call(name, args, ln) => {
                for a in args {
                    self.compile_expr(a);
                }
                self.emit(Instr::Call(name.clone(), args.len(), *ln));
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Runtime structures
// ---------------------------------------------------------------------------

// The unwind primitive: stack lengths captured at loop/try/call entry.
// The trace summarizes control stacks. These unwind marks are private
// runtime data and cannot be reconstructed from a sample.
#[derive(Clone, Copy)]
struct Mark {
    frames_len: usize,
    stack_len: usize,
    loop_stack_len: usize,
    try_stack_len: usize,
    call_stack_len: usize,
}

struct CallFrame {
    fn_name: String,
    // loop_stack depth at call time: the guard that makes 'break'/'continue'
    // unable to escape a function (mirrors the AST engine's signal check).
    loop_base: usize,
    mark: Mark,
    saved: Vec<Frame>,
}

struct LoopCtx {
    break_pc: usize,
    continue_pc: usize,
    mark: Mark,
    items: Vec<Value>,
    idx: usize,
    var: String,
}

struct TryCtx {
    handler_pc: usize,
    mark: Mark,
}

enum StepOut {
    Next,
    Ret(Value),
}

// A replay compares the canonical JSONL as the VM produces it. No
// second file, and no cadence-1 expansion of sparsely sampled traces.
enum TraceSink {
    Record(BufWriter<File>),
    Replay { lines: Lines<Cursor<String>>, ticks: u64 },
}

enum Sample<'a> {
    Dispatch(usize, &'a Instr),
    End(Option<&'a RuntimeError>),
}

pub struct Vm {
    frames: Vec<Frame>,
    stack: Vec<Value>,
    call_stack: Vec<CallFrame>,
    loop_stack: Vec<LoopCtx>,
    try_stack: Vec<TryCtx>,
    // While an imported program runs (exec_use's nested execute), this
    // is the try_stack length at import entry. A try frame from before
    // the import must NOT be handled by the nested loop: its handler_pc
    // indexes the importing code, not the imported code. Such errors
    // propagate to the caller's dispatch loop, which jumps to the
    // handler in the right instruction stream (host parity: the host
    // inlines the import, so try { use ... } fallback catches there).
    import_try_floor: Option<usize>,
    budget: Option<u64>,
    ticks: u64,
    fn_table: Vec<FnTemplate>,
    // Queue-16: mirrors host Interpreter.functions via MakeFn execution
    // (execution order, deduped); feeds the shared describe() builtin.
    declared_fns: Vec<String>,
    trace: Option<TraceSink>,
    snap_each: u64,
    snap_seq: u64,
    prints: Vec<String>,
    // Queue-17 inc 3: agent/goal/intent registry plus the audit log
    // shared with the AST engine.
    agent_state: AgentState,
    // Queue-17 inc 4: capability enforcement (AU-1 reference-monitor
    // style). cap_available is the embedder-supplied registry (the
    // `--grant` CLI flags; the differential harness runs headless with
    // an empty one), cap_granted is the program's live grants in
    // declaration order, and cap_memory is the store backing the
    // remember/recall capabilities.
    cap_available: Vec<String>,
    cap_granted: Vec<String>,
    cap_memory: Vec<(String, Value)>,
    // Queue-17 inc 4: the agent protocol's eval result is the last
    // statement's value (host run() returns exec_stmt's result);
    // Keep/ResetLast carry it here.
    last_value: Value,
    // Queue-17 inc 4: the agent loop records print() output into
    // interp.output instead of letting it reach the wire.
    capture_prints: bool,
    // use: directory that relative import paths resolve against.
    // Starts at "." (process cwd), matching the host's Interpreter
    // base_dir init (interpreter.py 113); rebased to each importing
    // file's directory while a `use` body runs (host exec_use).
    base_dir: PathBuf,
    // Infrastructure errors must survive any language-level fallback.
    trace_error: Option<String>,
}

impl Vm {
    pub fn new(budget: Option<u64>) -> Self {
        Vm {
            frames: vec![Rc::new(RefCell::new(Vec::new()))],
            stack: Vec::new(),
            call_stack: Vec::new(),
            loop_stack: Vec::new(),
            try_stack: Vec::new(),
            import_try_floor: None,
            budget,
            ticks: 0,
            fn_table: Vec::new(),
            declared_fns: Vec::new(),
            trace: None,
            snap_each: 0,
            snap_seq: 0,
            prints: Vec::new(),
            agent_state: AgentState::default(),
            cap_available: Vec::new(),
            cap_granted: Vec::new(),
            cap_memory: Vec::new(),
            last_value: Value::Null,
            capture_prints: false,
            trace_error: None,
            base_dir: PathBuf::from("."),
        }
    }

    // Queue-17 inc 4: the embedder-owned capability registry. The AST
    // engine keeps its registry empty (AU-1); only the agent CLI entry
    // point supplies one, via --grant.
    pub fn set_capabilities(&mut self, names: Vec<String>) {
        self.cap_available = names;
    }

    // Queue-17 inc 4: route print() output into the print record (the
    // agent wire must never interleave program output with JSON).
    pub fn set_capture_prints(&mut self) {
        self.capture_prints = true;
    }

    // Queue 20: host repl.run_file re-bases Interpreter.base_dir onto
    // the program file's directory (repl.py); 'bruh run' inherits that
    // so `use` paths resolve against the application's own directory.
    pub fn set_base_dir(&mut self, dir: std::path::PathBuf) {
        self.base_dir = dir;
    }

    // Print record accessors for the agent loop's output slicing.
    pub fn prints_len(&self) -> usize {
        self.prints.len()
    }

    pub fn prints_since(&self, offset: usize) -> Vec<String> {
        self.prints[offset..].to_vec()
    }

    // Queue-17 inc 4: the audit log as a Value, for the agent protocol's
    // audit command.
    pub fn audit_value(&self) -> Value {
        Value::List(self.agent_state.audit_log.clone())
    }

    // Queue-17 inc 4: describe() as the wire string (host describe()
    // returns a JSON text string; the agent payload embeds it as one).
    // Shared with the describe builtin via the one describe_json.
    pub fn describe_text(&self) -> String {
        let declared = &self.declared_fns;
        let agents = &self.agent_state.agents;
        let intents = &self.agent_state.intents;
        let goals = self.agent_state.goal_names();
        let audit_log = &self.agent_state.audit_log;
        crate::describe_json(&BuiltinState {
            declared,
            agents,
            intents,
            goals: &goals,
            audit_log,
            capabilities: &self.cap_granted,
        })
    }

    // Queue-17 inc 4: host run_goal (interpreter.py) - unknown goals
    // raise at line 0, otherwise the goal runs and the caller gets the
    // completion string. The goal_run audit entry precedes the call.
    pub fn run_goal(&mut self, name: &str) -> Result<Value, RuntimeError> {
        let f = match self.agent_state.goals.iter().find(|(n, _)| n == name) {
            Some((_, f)) => f.clone(),
            None => {
                return Err(RuntimeError::new(format!("no such goal: {}", py_repr(name)), 0));
            }
        };
        self.agent_state.audit_entry("goal_run", name, 0);
        self.run_function(&f, Vec::new())?;
        Ok(Value::Str(format!("goal {} completed", py_repr(name))))
    }

    // Queue-17 inc 4: the six default-registry capabilities
    // (capabilities.py). Every failure surfaces wrapped exactly like
    // the host: interpreter.py's eval_call catches non-BruhError
    // exceptions and re-raises them as "capability '<name>' failed:
    // <msg>" at the call-site line, and every registry error is such a
    // plain failure, so the wrap is unconditional here too.
    fn call_capability(
        &mut self,
        name: &str,
        args: Vec<Value>,
        ln: usize,
    ) -> Result<Value, RuntimeError> {
        let wrap = |msg: String| RuntimeError::new(format!("capability {} failed: {}", py_repr(name), msg), ln);
        match name {
            "remember" => {
                if args.len() != 2 {
                    return Err(wrap("remember(key, value) takes 2 arguments".into()));
                }
                let key = py_key_str(&args[0]);
                let value = args[1].clone();
                // Replace-by-key keeps the slot; new keys append.
                match self.cap_memory.iter_mut().find(|(k, _)| *k == key) {
                    Some(slot) => slot.1 = value,
                    None => self.cap_memory.push((key, value)),
                }
                Ok(Value::Str("ok".into()))
            }
            "recall" => {
                if args.len() != 1 {
                    return Err(wrap("recall(key) takes 1 argument".into()));
                }
                let key = py_key_str(&args[0]);
                Ok(match self.cap_memory.iter().find(|(k, _)| *k == key) {
                    Some((_, v)) => v.clone(),
                    None => Value::Null,
                })
            }
            "now" => {
                if !args.is_empty() {
                    return Err(wrap("now() takes no arguments".into()));
                }
                let secs = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs() as i64)
                    .unwrap_or(0);
                Ok(Value::Int(crate::bigint::Big::from_i64(secs)))
            }
            "today" => {
                if !args.is_empty() {
                    return Err(wrap("today() takes no arguments".into()));
                }
                let days = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map(|d| d.as_secs() / 86_400)
                    .unwrap_or(0) as i64;
                Ok(Value::Str(civil_date_from_days(days)))
            }
            "reverse" => {
                if args.len() != 1 {
                    return Err(wrap("reverse(text) takes 1 argument".into()));
                }
                match &args[0] {
                    Value::Str(s) => Ok(Value::Str(s.chars().rev().collect())),
                    _ => Err(wrap("reverse() expects a string".into())),
                }
            }
            "sum" => {
                if args.len() != 1 {
                    return Err(wrap("sum(values) takes 1 argument".into()));
                }
                let items = match &args[0] {
                    Value::List(l) => l.clone(),
                    _ => return Err(wrap("sum() expects a list".into())),
                };
                // int accumulation with float promotion on the first
                // float, exactly like the host; empty lists sum to 0.
                // Integer totals stay exact (bigint, peer review fix 8).
                let mut total_i = crate::bigint::Big::zero();
                let mut total_f: Option<f64> = None;
                for v in &items {
                    match v {
                        Value::Int(n) => match total_f {
                            Some(_) => total_f = Some(total_f.unwrap() + n.to_f64()),
                            None => total_i = total_i.add(n),
                        },
                        Value::Float(f) => match total_f {
                            Some(t) => total_f = Some(t + f),
                            None => total_f = Some(total_i.to_f64() + f),
                        },
                        _ => return Err(wrap("sum() expects a list of numbers".into())),
                    }
                }
                Ok(match total_f {
                    Some(f) => Value::Float(f),
                    None => Value::Int(total_i),
                })
            }
            other => Err(wrap(format!("capability {} is not available", py_repr(other)))),
        }
    }

    // Enable IR-3 snapshots: one JSON record per line, every `each`
    // instruction dispatches. The caller owns opening the file.
    pub fn set_snapshots(&mut self, writer: BufWriter<File>, each: u64) {
        self.trace = Some(TraceSink::Record(writer));
        self.snap_each = each.max(1);
    }

    pub fn set_replay(&mut self, text: String, each: u64, ticks: u64) {
        self.trace = Some(TraceSink::Replay { lines: Cursor::new(text).lines(), ticks });
        self.snap_each = each.max(1);
    }

    pub fn trace_error(&self) -> Option<&str> {
        self.trace_error.as_deref()
    }

    fn emit(&mut self, sample: Sample<'_>) -> Result<(), String> {
        let last = matches!(sample, Sample::End(_));
        let line = self.snapshot_line(sample);
        match &mut self.trace {
            Some(TraceSink::Record(w)) => {
                writeln!(w, "{}", line).map_err(|e| format!("snapshot write failed: {}", e))?;
                if last {
                    w.flush().map_err(|e| format!("snapshot flush failed: {}", e))?;
                }
            }
            Some(TraceSink::Replay { lines, .. }) => {
                match lines.next() {
                    Some(Ok(expected)) if expected == line => {}
                    _ => return Err(format!("trace mismatch on line {}", self.snap_seq + 1)),
                }
                if last && lines.next().is_some() {
                    return Err("extra trace records after end".into());
                }
            }
            None => unreachable!(),
        }
        self.snap_seq += 1;
        Ok(())
    }

    // Returns the last statement's value: the agent protocol's eval
    // result is run()'s return value (host exec_stmt result), and
    // ResetLast/Keep track it through the propagating statement list.
    pub fn run_program(&mut self, stmts: &[Stmt]) -> Result<Value, RuntimeError> {
        self.last_value = Value::Null;
        let mut c = Compiler::new();
        c.compile_program(stmts);
        self.fn_table = c.fn_table;
        let code = Rc::new(FnCode { instructions: c.out });
        let out = self.execute(&code);
        if self.trace.is_some() && self.trace_error.is_none() {
            self.trace_error = self.emit(Sample::End(out.as_ref().err())).err();
        }
        if let Some(e) = &self.trace_error {
            return Err(RuntimeError::new(e.clone(), 0));
        }
        out.map(|_| self.last_value.clone())
    }

    // -----------------------------------------------------------------------
    // Variable access (mirrors Engine::define/lookup/set/lookup_fn exactly)
    // -----------------------------------------------------------------------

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

    // Nearest binding that is a function; a non-function binding of the
    // same name is skipped and the search continues outward (host
    // semantics).
    fn lookup_fn(&self, name: &str) -> Option<Rc<FnDef>> {
        for frame in self.frames.iter().rev() {
            let vars = frame.borrow();
            if let Some((_, Value::Fn(f))) = vars.iter().rev().find(|(n, _)| n == name) {
                return Some(f.clone());
            }
        }
        None
    }

    // -----------------------------------------------------------------------
    // Marks and unwinding
    // -----------------------------------------------------------------------

    fn mark(&self) -> Mark {
        Mark {
            frames_len: self.frames.len(),
            stack_len: self.stack.len(),
            loop_stack_len: self.loop_stack.len(),
            try_stack_len: self.try_stack.len(),
            call_stack_len: self.call_stack.len(),
        }
    }

    // restore() truncates frames/stack/try_stack/call_stack to the mark.
    // loop_stack is deliberately NOT restored here: Break has already
    // popped its context, and Continue must keep the context alive (the
    // ForStep needs items/idx). Calls and errors use unwind() below.
    fn restore(&mut self, m: &Mark) {
        self.frames.truncate(m.frames_len);
        self.stack.truncate(m.stack_len);
        self.try_stack.truncate(m.try_stack_len);
        self.call_stack.truncate(m.call_stack_len);
    }

    // Exiting a function or entering a fallback also discards loops
    // created inside the abandoned region. A caller's loops survive.
    fn unwind(&mut self, m: &Mark) {
        self.restore(m);
        self.loop_stack.truncate(m.loop_stack_len);
    }

    // -----------------------------------------------------------------------
    // Function calls (re-entrant: map/filter/reduce callbacks run
    // mid-instruction through Rust recursion)
    // -----------------------------------------------------------------------

    fn run_function(&mut self, f: &Rc<FnDef>, args: Vec<Value>) -> Result<Value, RuntimeError> {
        // Queue-17 inc 4: depth guard mirroring the host's RecursionError
        // (CPython's default cap). Documented divergence: the native
        // message carries the 'line N: ' prefix like every other VM
        // error; the host's does not.
        if self.call_stack.len() >= 1000 {
            return Err(RuntimeError::new("maximum recursion depth exceeded", f.line));
        }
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
        let code = match &f.vcode {
            Some(c) => c.clone(),
            None => {
                return Err(RuntimeError::new(
                    format!(
                        "internal error: function '{}' has no bytecode in the VM tier",
                        f.name
                    ),
                    f.line,
                ))
            }
        };
        // The call frame sits on top of the closure's captured frames,
        // shared by Rc, so closures mutate their defining environment by
        // reference like the host.
        // Capture the caller's lexical depth before switching to the callee.
        let mark = self.mark();
        let saved = mem::replace(&mut self.frames, f.captured.clone());
        self.frames.push(Rc::new(RefCell::new(Vec::new())));
        for (p, a) in f.params.iter().zip(args.into_iter()) {
            self.define(p, a);
        }
        self.call_stack.push(CallFrame {
            fn_name: f.name.clone(),
            loop_base: self.loop_stack.len(),
            mark,
            saved,
        });
        let out = self.execute(&code);
        // Cleanup on EVERY exit path (Ok and Err): pop the call frame,
        // restore the caller's frames, unwind all stacks to the mark.
        if let Some(cf) = self.call_stack.pop() {
            self.frames = cf.saved;
            self.unwind(&cf.mark);
        }
        out
    }

    // `use` (host interpreter.py exec_use): load an imported file,
    // parse it, and execute it inline in THIS VM - same variables,
    // same budget, same try/frames/trace context. The imported
    // program's value is discarded (host exec_use returns None).
    fn exec_use(&mut self, path: &str, ln: usize) -> Result<(), RuntimeError> {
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
            // Documented divergence: the host embeds Python OSError text;
            // native embeds Rust io::Error Display text.
            RuntimeError::new(format!("use: cannot load '{}': {}", path, e), ln)
        })?;
        // Lexer/parser errors from the imported file carry their own
        // "line N: " prefix already (host propagates them unwrapped).
        let toks = crate::tokenize(&source).map_err(RuntimeError::raw)?;
        let stmts = crate::Parser::new(toks).parse_program().map_err(RuntimeError::raw)?;
        // The imported file's directory becomes the base for further
        // relative imports (host: dirname(abspath(full))).
        let next_base = full
            .canonicalize()
            .ok()
            .and_then(|c| c.parent().map(|p| p.to_path_buf()))
            .or_else(|| full.parent().map(|p| p.to_path_buf()))
            .unwrap_or_else(|| PathBuf::from("."));
        let saved_base = mem::replace(&mut self.base_dir, next_base);
        // Try-frame floor: frames pushed before this import belong to
        // the importing code and must be handled by its dispatch loop
        // (see the import_try_floor doc on the struct). Restored on
        // every path so nested imports compose.
        let floor = self.try_stack.len();
        let saved_floor = mem::replace(&mut self.import_try_floor, Some(floor));
        // Compile with a fresh Compiler: compile_stmt_list (NOT
        // compile_program, which sets propagate=true) so the imported
        // statements discard their values like the host's inline
        // exec_stmt loop. fn_table is shared so functions defined in
        // the imported file stay callable after this returns.
        let mut c = Compiler::new();
        c.fn_table = mem::replace(&mut self.fn_table, Vec::new());
        c.compile_stmt_list(&stmts);
        self.fn_table = c.fn_table;
        let code = Rc::new(FnCode { instructions: c.out });
        // Recursive execute: shares ticks/budget/try_stack/frames/stack
        // and snapshot sampling, so traces stay one flat deterministic
        // sequence (host budget-shared parity for free).
        let out = self.execute(&code);
        self.base_dir = saved_base;
        self.import_try_floor = saved_floor;
        // Propagate runtime errors from the imported program on every
        // path (host/AST parity: exec_use lets them escape; try/break
        // around `use` and budget errors must see them too). The
        // imported program's value itself is discarded (host parity:
        // run() returns None from exec_use). Edge divergence: a
        // top-level `return` inside an imported file surfaces here as
        // Ok(value) and is discarded, while the host propagates it.
        out?;
        Ok(())
    }

    // -----------------------------------------------------------------------
    // Dispatch loop
    // -----------------------------------------------------------------------

    // IR-3 snapshot: one JSON object per line, hand-rolled (zero
    // dependencies). Records are deterministic - two runs of the same
    // program and flags produce byte-identical files, which is the
    // replay/evidence contract in docs/native-spec.md.
    fn snapshot_line(&self, sample: Sample<'_>) -> String {
        let mut s = String::new();
        match sample {
            Sample::Dispatch(pc, instr) => {
                s.push_str(&format!("{{\"seq\":{},\"pc\":{},\"instr\":", self.snap_seq, pc));
                json_escape(instr_name(instr), &mut s);
            }
            Sample::End(error) => {
                s.push_str(&format!("{{\"end\":2,\"each\":{},\"error\":", self.snap_each));
                match error {
                    Some(e) => json_escape(&e.to_string(), &mut s),
                    None => s.push_str("null"),
                }
                s.push_str(",\"prints\":[");
                for (i, text) in self.prints.iter().enumerate() {
                    if i > 0 {
                        s.push(',');
                    }
                    json_escape(text, &mut s);
                }
                s.push(']');
            }
        }
        s.push_str(",\"ticks\":");
        s.push_str(&self.ticks.to_string());
        s.push_str(",\"budget\":");
        match self.budget {
            Some(b) => s.push_str(&b.to_string()),
            None => s.push_str("null"),
        }
        s.push_str(",\"stack\":[");
        for (n, v) in self.stack.iter().enumerate() {
            if n > 0 {
                s.push(',');
            }
            json_value(v, &mut s);
        }
        s.push_str("],\"frames\":[");
        for (n, frame) in self.frames.iter().enumerate() {
            if n > 0 {
                s.push(',');
            }
            let vars = frame.borrow();
            s.push('[');
            for (m, (name, v)) in vars.iter().enumerate() {
                if m > 0 {
                    s.push(',');
                }
                s.push_str("{\"name\":");
                json_escape(name, &mut s);
                s.push_str(",\"value\":");
                json_value(v, &mut s);
                s.push('}');
            }
            s.push(']');
        }
        s.push_str("],\"calls\":[");
        for (n, cf) in self.call_stack.iter().enumerate() {
            if n > 0 {
                s.push(',');
            }
            json_escape(&cf.fn_name, &mut s);
        }
        s.push_str("],\"loops\":[");
        for (n, lc) in self.loop_stack.iter().enumerate() {
            if n > 0 {
                s.push(',');
            }
            s.push_str("{\"var\":");
            json_escape(&lc.var, &mut s);
            s.push_str(",\"idx\":");
            s.push_str(&lc.idx.to_string());
            s.push('}');
        }
        s.push_str("],\"traps\":[");
        for (n, tc) in self.try_stack.iter().enumerate() {
            if n > 0 {
                s.push(',');
            }
            s.push_str(&tc.handler_pc.to_string());
        }
        // Capability grant state stays empty by design (AU-1): the native
        // runtime keeps no grant registry, so a program can never grant
        // itself a capability. Denials are recorded in the audit log.
        s.push_str("],\"grants\":[]");
        s.push('}');
        s
    }

    fn execute(&mut self, code: &Rc<FnCode>) -> Result<Value, RuntimeError> {
        let mut pc: usize = 0;
        loop {
            if pc >= code.instructions.len() {
                return Ok(Value::Null);
            }
            // Count dispatched instructions only. Exactly N are eligible
            // under a budget of N, including zero for a zero budget.
            if let Some(b) = self.budget {
                if self.ticks >= b {
                    let line = instr_line(&code.instructions[pc]);
                    return Err(RuntimeError::new(
                        format!("execution budget exceeded ({} steps)", b),
                        line,
                    ));
                }
            }
            if let Some(TraceSink::Replay { ticks, .. }) = &self.trace {
                if self.ticks >= *ticks {
                    self.trace_error = Some("replay exceeded recorded dispatch count".into());
                }
            }
            if let Some(e) = &self.trace_error {
                return Err(RuntimeError::new(e.clone(), 0));
            }
            self.ticks += 1;
            if self.snap_each > 0 && self.ticks % self.snap_each == 0 {
                if let Err(e) = self.emit(Sample::Dispatch(pc, &code.instructions[pc])) {
                    self.trace_error = Some(e.clone());
                    return Err(RuntimeError::new(e, 0));
                }
            }
            let instr = code.instructions[pc].clone();
            pc += 1;
            match self.step(instr, &mut pc) {
                Ok(StepOut::Next) => {}
                Ok(StepOut::Ret(v)) => return Ok(v),
                Err(e) => {
                    // try/fallback: only a handler at the CURRENT call depth
                    // catches. A handler recorded at a shallower call depth
                    // (the error was raised inside a callee) lets the error
                    // propagate up through Rust recursion, where each
                    // enclosing run_function unwinds its frame before the
                    // error resurfaces in the caller's dispatch loop — this
                    // exactly reproduces the host's lexical try semantics.
                    let d = self.call_stack.len();
                    match self.try_stack.last() {
                        None => return Err(e),
                        Some(ctx) => {
                            if let Some(floor) = self.import_try_floor {
                                if self.try_stack.len() <= floor {
                                    // Every live frame predates the import;
                                    // the handler pc belongs to the importing
                                    // code, so let the caller's loop catch.
                                    return Err(e);
                                }
                            }
                            if ctx.mark.call_stack_len < d {
                                return Err(e);
                            }
                            let ctx = self.try_stack.pop().unwrap();
                            self.unwind(&ctx.mark);
                            self.define("err", Value::Str(e.to_string()));
                            pc = ctx.handler_pc;
                        }
                    }
                }
            }
        }
    }

    fn step(&mut self, instr: Instr, pc: &mut usize) -> Result<StepOut, RuntimeError> {
        match instr {
            Instr::LoadConst(v) => {
                self.stack.push(v);
            }
            Instr::LoadName(name, ln) => {
                let v = self.lookup(&name).ok_or_else(|| {
                    RuntimeError::new(format!("undefined variable '{}'", name), ln)
                })?;
                self.stack.push(v);
            }
            Instr::StoreName(name) => {
                let v = self.stack.pop().unwrap_or(Value::Null);
                self.define(&name, v);
            }
            Instr::AssignName(name, ln) => {
                let v = self.stack.pop().unwrap_or(Value::Null);
                self.set(&name, v, ln)?;
            }
            Instr::Pop => {
                self.stack.pop();
            }
            Instr::Dup => {
                let t = self.stack.last().cloned();
                match t {
                    Some(v) => self.stack.push(v),
                    None => self.stack.push(Value::Null),
                }
            }
            Instr::Binary(op, ln) => {
                let right = self.stack.pop().unwrap_or(Value::Null);
                let left = self.stack.pop().unwrap_or(Value::Null);
                let v = binary_op(&op, left, right, ln)?;
                self.stack.push(v);
            }
            Instr::Unary(op, ln) => {
                let v = self.stack.pop().unwrap_or(Value::Null);
                let v = unary_op(&op, v, ln)?;
                self.stack.push(v);
            }
            Instr::MakeList(n) => {
                let mut items = Vec::with_capacity(n);
                for _ in 0..n {
                    items.push(self.stack.pop().unwrap_or(Value::Null));
                }
                items.reverse(); // stack order was right-to-left
                self.stack.push(Value::List(items));
            }
            Instr::MakeMap(keys, n) => {
                let mut vals = Vec::with_capacity(n);
                for _ in 0..n {
                    vals.push(self.stack.pop().unwrap_or(Value::Null));
                }
                vals.reverse();
                self.stack.push(crate::map_literal(keys.into_iter().zip(vals)));
            }
            Instr::IndexGet(ln) => {
                let idx = self.stack.pop().unwrap_or(Value::Null);
                let obj = self.stack.pop().unwrap_or(Value::Null);
                let v = read_index(&obj, &idx).map_err(|m| RuntimeError::new(m, ln))?;
                self.stack.push(v);
            }
            Instr::IndexSetVar(name, nidx, ln) => {
                // Stack layout: [idx0 .. idxN-1, value] with value on top.
                let value = self.stack.pop().unwrap_or(Value::Null);
                let start = self.stack.len().saturating_sub(nidx);
                let idxs: Vec<Value> = self.stack.drain(start..).collect();
                let mut obj = self.lookup(&name).ok_or_else(|| {
                    RuntimeError::new(format!("undefined variable '{}'", name), ln)
                })?;
                write_path(&mut obj, &idxs, value).map_err(|m| RuntimeError::new(m, ln))?;
                self.set(&name, obj, ln)?;
            }
            Instr::Call(name, nargs, ln) => {
                let mut vals = Vec::with_capacity(nargs);
                for _ in 0..nargs {
                    vals.push(self.stack.pop().unwrap_or(Value::Null));
                }
                vals.reverse();
                let result = if name == "print" && (self.trace.is_some() || self.capture_prints) {
                    let text = crate::print_text(&vals, ln)?;
                    if matches!(self.trace, Some(TraceSink::Record(_))) {
                        println!("{}", text);
                    }
                    self.prints.push(text);
                    Value::Null
                } else if is_builtin_name(&name) {
                    // One builtin implementation shared with the AST engine;
                    // invoke runs user functions through the VM's own
                    // run_function, so map/filter/reduce work over closures
                    // in both tiers.
                    let declared = self.declared_fns.clone();
                    let agents = self.agent_state.agents.clone();
                    let intents = self.agent_state.intents.clone();
                    let goals = self.agent_state.goal_names();
                    let audit_log = self.agent_state.audit_log.clone();
                    // The VM agent path passes the live grant list; the
                    // AST tier (Engine) always passes an empty one (AU-1).
                    let caps = self.cap_granted.clone();
                    let state = BuiltinState {
                        declared: &declared,
                        agents: &agents,
                        intents: &intents,
                        goals: &goals,
                        audit_log: &audit_log,
                        capabilities: &caps,
                    };
                    let mut invoke = |f: &Rc<FnDef>, a: Vec<Value>| -> Result<Value, RuntimeError> {
                        self.run_function(f, a)
                    };
                    call_builtin(&name, vals, ln, &state, &mut invoke)?
                } else if self.cap_granted.iter().any(|n| *n == name) {
                    // AU-1 reference monitor: the Call arm IS the gate.
                    // Every granted-capability call is audited at the
                    // call site; errors are wrapped exactly like the
                    // host's interpreter.py boundary (plain failures
                    // become "capability '<name>' failed: <msg>").
                    self.agent_state.audit_entry("capability_call", &name, ln);
                    self.call_capability(&name, vals, ln)?
                } else {
                    match self.lookup_fn(&name) {
                        Some(f) => self.run_function(&f, vals)?,
                        None => {
                            return Err(RuntimeError::new(
                                format!("unknown function or capability '{}'", name),
                                ln,
                            ));
                        }
                    }
                };
                self.stack.push(result);
            }
            Instr::MakeFn(idx) => {
                let t = self.fn_table[idx].clone();
                // Queue-16: record the declaration when it EXECUTES (host
                // exec_fn appends at run time, deduped by name), so dead
                // branches stay out of describe() just like on the host.
                if !self.declared_fns.iter().any(|n| *n == t.name) {
                    self.declared_fns.push(t.name.clone());
                }
                let f = Rc::new(FnDef {
                    name: t.name.clone(),
                    params: t.params.clone(),
                    body: Vec::new(),
                    captured: self.frames.clone(),
                    line: t.line,
                    vcode: Some(t.code.clone()),
                });
                self.stack.push(Value::Fn(f));
            }
            Instr::Return(ln) => {
                if self.call_stack.is_empty() {
                    return Err(RuntimeError::new("'return' outside of a function", ln));
                }
                let v = self.stack.pop().unwrap_or(Value::Null);
                return Ok(StepOut::Ret(v));
            }
            Instr::Break(ln) => {
                if self.loop_stack.is_empty() {
                    return Err(RuntimeError::new("'break' outside of a loop", ln));
                }
                if let Some(cf) = self.call_stack.last() {
                    if self.loop_stack.len() <= cf.loop_base {
                        return Err(RuntimeError::new(
                            format!("'break' cannot escape function '{}'", cf.fn_name),
                            ln,
                        ));
                    }
                }
                let ctx = self.loop_stack.pop().unwrap();
                self.restore(&ctx.mark);
                *pc = ctx.break_pc;
            }
            Instr::Continue(ln) => {
                if self.loop_stack.is_empty() {
                    return Err(RuntimeError::new("'continue' outside of a loop", ln));
                }
                if let Some(cf) = self.call_stack.last() {
                    if self.loop_stack.len() <= cf.loop_base {
                        return Err(RuntimeError::new(
                            format!("'continue' cannot escape function '{}'", cf.fn_name),
                            ln,
                        ));
                    }
                }
                // Keep the loop context alive (ForStep needs items/idx).
                let (mark, cpc) = {
                    let ctx = self.loop_stack.last().unwrap();
                    (ctx.mark, ctx.continue_pc)
                };
                self.restore(&mark);
                *pc = cpc;
            }
            Instr::Jump(t) => {
                *pc = t;
            }
            Instr::JumpIfFalsy(t) => {
                let v = self.stack.pop().unwrap_or(Value::Null);
                if !truthy(&v) {
                    *pc = t;
                }
            }
            Instr::JumpIfTruthy(t) => {
                let v = self.stack.pop().unwrap_or(Value::Null);
                if truthy(&v) {
                    *pc = t;
                }
            }
            Instr::BlockBegin => {
                self.frames.push(Rc::new(RefCell::new(Vec::new())));
            }
            Instr::BlockEnd => {
                self.frames.pop();
            }
            Instr::WhileBegin(break_pc, continue_pc) => {
                let mark = self.mark();
                self.loop_stack.push(LoopCtx {
                    break_pc,
                    continue_pc,
                    mark,
                    items: Vec::new(),
                    idx: 0,
                    var: String::new(),
                });
            }
            Instr::WhileEnd => {
                self.loop_stack.pop();
            }
            Instr::ForBegin(name, ln, body_pc, break_pc, continue_pc, end_pc) => {
                let iter = self.stack.pop().unwrap_or(Value::Null);
                let items = match iter {
                    Value::List(l) => l,
                    other => {
                        return Err(RuntimeError::new(
                            format!("for-in expects a list, got {}", stringify(&other)),
                            ln,
                        ))
                    }
                };
                let mark = self.mark();
                self.loop_stack.push(LoopCtx {
                    break_pc,
                    continue_pc,
                    mark,
                    items,
                    idx: 0,
                    var: name.clone(),
                });
                if self.loop_stack.last().unwrap().items.is_empty() {
                    // Empty list: pop the context and skip to the end, so
                    // the loop-depth bookkeeping nets to zero (AST engine).
                    self.loop_stack.pop();
                    *pc = end_pc;
                } else {
                    let first = self.loop_stack.last().unwrap().items[0].clone();
                    self.define(&name, first);
                    *pc = body_pc;
                }
            }
            Instr::ForStep(body_pc) => {
                let (var, item) = {
                    let ctx = self.loop_stack.last_mut().unwrap();
                    ctx.idx += 1;
                    let item = if ctx.idx < ctx.items.len() {
                        Some(ctx.items[ctx.idx].clone())
                    } else {
                        None
                    };
                    (ctx.var.clone(), item)
                };
                if let Some(v) = item {
                    self.define(&var, v);
                    *pc = body_pc;
                } else {
                    self.loop_stack.pop();
                }
            }
            Instr::TryBegin(handler) => {
                let mark = self.mark();
                self.try_stack.push(TryCtx {
                    handler_pc: handler,
                    mark,
                });
            }
            Instr::TryEnd => {
                self.try_stack.pop();
            }
            Instr::DeclareAgent(name) => {
                self.agent_state.register_agent(&name);
            }
            Instr::DeclareGoal(idx) => {
                let t = self.fn_table[idx].clone();
                // Mirrors the AST engine's Goal arm: a parameterless
                // closure held in the goal registry, captured at
                // declaration time, pushed nowhere and callable nowhere.
                let f = Rc::new(FnDef {
                    name: format!("goal:{}", t.name),
                    params: Vec::new(),
                    body: Vec::new(),
                    captured: self.frames.clone(),
                    line: t.line,
                    vcode: Some(t.code.clone()),
                });
                self.agent_state.register_goal(t.name.clone(), f);
            }
            Instr::DeclareIntent(text) => {
                self.agent_state.register_intent(&text);
            }
            Instr::DeclareCapability(name, ln) => {
                // AU-1 two-sided gate, mirroring host exec_capability:
                // names in the embedder-owned registry are granted on
                // first declaration (audited once); everything else is
                // a denial that is audited BEFORE raising, exactly like
                // the host reference monitor - the denial is evidence
                // even when a fallback catches it.
                if self.cap_available.iter().any(|n| *n == name) {
                    if !self.cap_granted.iter().any(|n| *n == name) {
                        self.cap_granted.push(name.clone());
                        self.agent_state.audit_entry("capability_granted", &name, ln);
                    }
                } else {
                    self.agent_state.audit_entry("capability_denied", &name, ln);
                    return Err(RuntimeError::new(capability_denied_msg(&name), ln));
                }
            }
            Instr::Use(path, ln) => {
                // Imported programs load, compile and run at run time
                // (Vm::exec_use), sharing this VM's variables, budget and
                // trace context exactly as the host executes them inline.
                self.exec_use(&path, ln)?;
            }
            Instr::Keep => {
                // Propagating statement lists keep the statement's value
                // as the program's last-statement result.
                let v = self.stack.pop().unwrap_or(Value::Null);
                self.last_value = v;
            }
            Instr::ResetLast => {
                self.last_value = Value::Null;
            }
            // Reserved per the spec, never emitted (see header).
            Instr::Tick(ln) => {
                return Err(RuntimeError::new(
                    "internal error: Tick is reserved and never emitted",
                    ln,
                ));
            }
            Instr::CheckCapability => {
                return Err(RuntimeError::new(
                    "internal error: CheckCapability is reserved and never emitted",
                    0,
                ));
            }
        }
        Ok(StepOut::Next)
    }
}

// Queue-17 inc 4: capability-memory keys are strings, exactly like the
// host's `key if isinstance(key, str) else str(key)` coercion (host
// probes: remember(5, ...) is recalled by recall("5")... in reverse
// the Python str() of 5 is "5"; floats render Python-style, so an
// integral float keeps the ".0" suffix). Documented divergences: an
// integral float beyond 1e15 renders via Rust's float formatting
// instead of Python's repr, and list/map keys fall back to the
// language's stringify (nested quoting differs from Python repr).
fn py_key_str(v: &Value) -> String {
    match v {
        Value::Str(s) => s.clone(),
        Value::Int(n) => n.to_string(),
        Value::Float(f) => {
            if f.fract() == 0.0 && f.abs() < 1e16 {
                format!("{:.1}", f)
            } else {
                f.to_string()
            }
        }
        Value::Bool(b) => if *b { "True".into() } else { "False".into() },
        other => crate::stringify(other),
    }
}

// Howard Hinnant's civil-from-days algorithm: days since the Unix
// epoch to a UTC ISO date, no chrono dependency.
fn civil_date_from_days(days: i64) -> String {
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = if m <= 2 { y + 1 } else { y };
    format!("{:04}-{:02}-{:02}", year, m, d)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn trace_write_and_flush_errors_fail_the_run() {
        // Opening our own manifest read-only makes both failures
        // reproducible across platforms without special devices.
        for (capacity, action) in [(1, "write"), (4096, "flush")] {
            let file = File::open(concat!(env!("CARGO_MANIFEST_DIR"), "/Cargo.toml")).unwrap();
            let mut vm = Vm::new(None);
            vm.set_snapshots(BufWriter::with_capacity(capacity, file), 1);
            let err = vm.run_program(&[]).unwrap_err();
            assert!(err.to_string().contains(&format!("snapshot {} failed", action)));
        }
    }
}
