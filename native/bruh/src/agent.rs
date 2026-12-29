// Native agent protocol loop (queue 17 inc 4).
//
// Speaks the same line protocol as the host REPL's agent mode
// (repl.py agent_mode): one JSON request per line on stdin, one JSON
// payload per line on stdout. The VM tier backs every request, so
// print capture, the audit log, and the AU-1 capability gate all run
// under the same instruction dispatcher that guards execution
// budgets.
//
// Documented divergences from the host:
//   - 'inspect' is not part of the native command set; features
//     lists the remaining seven commands.
//   - Bad-JSON errors embed this parser's message; the host embeds
//     the Python exception text from json.loads (repl.py:219).
//   - A lone (unpaired) surrogate in a \u escape degrades to U+FFFD
//     in the shared reader; the host's json.loads keeps it.
//   - The host wraps dispatch in redirect_stdout so prints never
//     reach the wire; capture_prints on the VM provides the same
//     guarantee (interp.output is the real record on both sides).
use std::io::{BufRead, Write};

use crate::vm::Vm;
use crate::{py_repr, stringify, tokenize, JValue, JsonReader, Parser, Value};

// The AU-1 registry names the embedder may grant with --grant: the
// same six capabilities the host's default_registry exposes
// (capabilities.py). Anything else is refused at startup.
const CAP_NAMES: [&str; 6] = ["now", "recall", "remember", "reverse", "sum", "today"];

// Commands the native loop answers (host AGENT_COMMANDS minus
// inspect, which is not native yet).
const COMMANDS: [&str; 7] = ["audit", "describe", "eval", "features", "goal", "new", "run"];

pub fn run_agent(args: &[String]) -> ! {
    let mut grants: Vec<String> = Vec::new();
    let mut i = 0;
    while i < args.len() {
        if args[i] == "--grant" {
            if i + 1 >= args.len() {
                eprintln!("agent: --grant requires a capability name");
                std::process::exit(2);
            }
            let name = &args[i + 1];
            if !CAP_NAMES.contains(&name.as_str()) {
                eprintln!("agent: unknown capability '{}'", name);
                std::process::exit(2);
            }
            if !grants.iter().any(|g| g == name) {
                grants.push(name.clone());
            }
            i += 2;
        } else {
            eprintln!("agent: unexpected argument '{}'", args[i]);
            std::process::exit(2);
        }
    }

    let mut vm = Vm::new(None);
    vm.set_capabilities(grants.clone());
    vm.set_capture_prints();

    for line in std::io::stdin().lock().lines() {
        let line = match line {
            Ok(l) => l,
            Err(_) => std::process::exit(0),
        };
        let trimmed = line.trim();
        if trimmed.is_empty() {
            // The host gives blank lines no response at all.
            continue;
        }
        let payload = handle_request(&mut vm, trimmed, &grants);
        let out = std::io::stdout();
        let mut lock = out.lock();
        if writeln!(lock, "{}", payload).is_err() || lock.flush().is_err() {
            std::process::exit(0);
        }
    }
    std::process::exit(0)
}

fn handle_request(vm: &mut Vm, line: &str, grants: &[String]) -> String {
    let req = match parse_request(line) {
        Ok(req) => req,
        Err(msg) => return err_payload(&format!("bad JSON: {}", msg)),
    };
    // Host step 2: the request must be a JSON object with a string
    // 'cmd' field; anything else (including non-object documents)
    // gets the same fixed message.
    let pairs = match &req {
        JValue::Map(pairs) => pairs,
        _ => return err_payload("request must be a JSON object with a string 'cmd' field"),
    };
    let cmd = match pairs.iter().find(|(k, _)| k == "cmd") {
        Some((_, JValue::Str(s))) => s.clone(),
        _ => return err_payload("request must be a JSON object with a string 'cmd' field"),
    };

    match cmd.as_str() {
        "features" => {
            let cmds: Vec<String> = COMMANDS.iter().map(|c| c.to_string()).collect();
            ok_payload(&format!(
                "\"commands\": {}, \"schema\": 1",
                dumps_string_list(&cmds)
            ))
        }
        "describe" => {
            // describe_text() is the pretty-printed form shared with the
            // describe() builtin; the wire payload carries the same data
            // as a compact JSON object (json.dumps(payload) style).
            let text = vm.describe_text();
            let mut reader = JsonReader { b: text.as_bytes(), i: 0 };
            match reader.value() {
                Ok(parsed) => {
                    ok_payload(&format!("\"result\": {}", dumps_jvalue(&parsed)))
                }
                Err(msg) => err_payload(&format!("internal error: {}", msg)),
            }
        }
        "audit" => ok_payload(&format!("\"result\": {}", dumps_value(&vm.audit_value()))),
        "new" => {
            // Host step: replace the interpreter (fresh memory,
            // grants and audit); the registry itself persists, so the
            // --grant availability survives the reset.
            let mut fresh = Vm::new(None);
            fresh.set_capabilities(grants.to_vec());
            fresh.set_capture_prints();
            *vm = fresh;
            ok_payload("\"result\": \"fresh interpreter\"")
        }
        "eval" | "run" => {
            let source = match pairs.iter().find(|(k, _)| k == "source") {
                Some((_, JValue::Str(s))) => s.clone(),
                _ => return err_payload(&format!("'{}' requires a string 'source'", cmd)),
            };
            let toks = match tokenize(&source) {
                Ok(t) => t,
                Err(msg) => return err_payload(&msg),
            };
            let stmts = match Parser::new(toks).parse_program() {
                Ok(s) => s,
                Err(msg) => return err_payload(&msg),
            };
            // Host offset: output records only what THIS request
            // printed (interp.output is captured, never on the wire).
            let offset = vm.prints_len();
            match vm.run_program(&stmts) {
                Ok(value) => {
                    let output = dumps_string_list(&vm.prints_since(offset));
                    if cmd == "eval" {
                        ok_payload(&format!(
                            "\"output\": {}, \"result\": {}, \"ok\": true",
                            output,
                            dumps_string(&stringify(&value))
                        ))
                    } else {
                        ok_payload(&format!("\"output\": {}, \"ok\": true", output))
                    }
                }
                Err(e) => err_payload(&e.to_string()),
            }
        }
        "goal" => {
            let name = match pairs.iter().find(|(k, _)| k == "name") {
                Some((_, JValue::Str(s))) => s.clone(),
                _ => return err_payload("'goal' requires a string 'name'"),
            };
            let offset = vm.prints_len();
            match vm.run_goal(&name) {
                Ok(value) => {
                    let result = match &value {
                        Value::Str(s) => s.clone(),
                        other => stringify(other),
                    };
                    ok_payload(&format!(
                        "\"result\": {}, \"output\": {}, \"ok\": true",
                        dumps_string(&result),
                        dumps_string_list(&vm.prints_since(offset))
                    ))
                }
                Err(e) => err_payload(&e.to_string()),
            }
        }
        other => err_payload(&format!("unknown cmd {}", py_repr(other))),
    }
}

// Parse one request document. Duplicate object keys fold last-wins
// at the first position (Python dict semantics); trailing data after
// the value is refused (json.loads requires a full document).
fn parse_request(line: &str) -> Result<JValue, String> {
    let mut r = JsonReader { b: line.as_bytes(), i: 0 };
    let mut v = r.value()?;
    r.ws();
    if r.peek().is_some() {
        return Err("extra data after the JSON value".into());
    }
    if let JValue::Map(pairs) = &mut v {
        let mut i = 0;
        while i < pairs.len() {
            let key = pairs[i].0.clone();
            let mut j = i + 1;
            while j < pairs.len() {
                if pairs[j].0 == key {
                    pairs[i].1 = std::mem::replace(&mut pairs[j].1, JValue::Null);
                    pairs.remove(j);
                } else {
                    j += 1;
                }
            }
            i += 1;
        }
    }
    Ok(v)
}

// Success payloads carry "ok": true LAST (payload.setdefault after
// the dispatch dict is built); errors carry it FIRST.
fn ok_payload(rest: &str) -> String {
    format!("{{{}, \"ok\": true}}", rest)
}

fn err_payload(msg: &str) -> String {
    format!("{{\"ok\": false, \"error\": {}}}", dumps_string(msg))
}

// json.dumps(ensure_ascii=True) escaping: shortcuts for the control
// characters, lowercase \uXXXX otherwise, surrogate pairs above
// U+FFFF. Pass-through is exactly 0x20..=0x7e except " and \.
fn dumps_string(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for c in s.chars() {
        let n = c as u32;
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            _ if n < 0x20 => out.push_str(&format!("\\u{:04x}", n)),
            _ if n <= 0x7e => out.push(c),
            _ if n <= 0xffff => out.push_str(&format!("\\u{:04x}", n)),
            _ => {
                let p = n - 0x10000;
                out.push_str(&format!(
                    "\\u{:04x}\\u{:04x}",
                    0xd800 + (p >> 10),
                    0xdc00 + (p & 0x3ff)
                ));
            }
        }
    }
    out.push('"');
    out
}

fn dumps_string_list(items: &[String]) -> String {
    if items.is_empty() {
        return "[]".to_string();
    }
    let parts: Vec<String> = items.iter().map(|s| dumps_string(s)).collect();
    format!("[{}]", parts.join(", "))
}

// Wire rendering for parsed JSON (the describe object). python's
// json.dumps separators are ", " and ": ".
fn dumps_jvalue(v: &JValue) -> String {
    match v {
        JValue::Null => "null".to_string(),
        JValue::Bool(b) => if *b { "true" } else { "false" }.to_string(),
        JValue::Int(n) => n.to_string(),
        JValue::Float(f) => dumps_string(&format!("{}", f)),
        JValue::Str(s) => dumps_string(s),
        JValue::List(items) => {
            if items.is_empty() {
                return "[]".to_string();
            }
            let parts: Vec<String> = items.iter().map(dumps_jvalue).collect();
            format!("[{}]", parts.join(", "))
        }
        JValue::Map(pairs) => {
            if pairs.is_empty() {
                return "{}".to_string();
            }
            let parts: Vec<String> = pairs
                .iter()
                .map(|(k, v)| format!("{}: {}", dumps_string(k), dumps_jvalue(v)))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

// Wire rendering for bruh Values (the audit list). python's
// json.dumps separators are ", " and ": ".
fn dumps_value(v: &Value) -> String {
    match v {
        Value::Null => "null".to_string(),
        Value::Bool(b) => if *b { "true" } else { "false" }.to_string(),
        Value::Int(n) => n.to_string(),
        Value::Float(_) => dumps_string(&stringify(v)),
        Value::Str(s) => dumps_string(s),
        Value::List(items) => {
            if items.is_empty() {
                return "[]".to_string();
            }
            let parts: Vec<String> = items.iter().map(dumps_value).collect();
            format!("[{}]", parts.join(", "))
        }
        Value::Map(pairs) => {
            if pairs.is_empty() {
                return "{}".to_string();
            }
            let parts: Vec<String> = pairs
                .iter()
                .map(|(k, v)| format!("{}: {}", dumps_string(k), dumps_value(v)))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
        Value::Fn(f) => dumps_string(&format!("<fn {}>", f.name)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn escaper_matches_json_dumps_ascii() {
        assert_eq!(dumps_string("plain"), "\"plain\"");
        assert_eq!(
            dumps_string("q\" b\\ s\nn\tt\u{8}\u{c}\u{7}\u{7f}"),
            "\"q\\\" b\\\\ s\\nn\\tt\\b\\f\\u0007\\u007f\""
        );
        assert_eq!(dumps_string("\u{e9}"), "\"\\u00e9\"");
        assert_eq!(dumps_string("\u{1f600}"), "\"\\ud83d\\ude00\"");
    }

    #[test]
    fn parse_request_dedupes_last_wins_and_rejects_trailing_data() {
        assert!(parse_request("{} {}").is_err());
        let v = parse_request("{\"cmd\": \"eval\", \"cmd\": \"run\"}").unwrap();
        if let JValue::Map(pairs) = v {
            assert_eq!(pairs.len(), 1);
            assert_eq!(pairs[0].0, "cmd");
            assert!(matches!(&pairs[0].1, JValue::Str(s) if s == "run"));
        } else {
            panic!("expected a map");
        }
    }
}