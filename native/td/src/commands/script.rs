//! The `python execute` command: Python source for the python.execute Command.

use std::io::Read;

use serde_json::{Value, json};

use super::options::{Builder, Dedicated, Options, invalid, require};
use crate::client::Result;

pub fn command(path: &[&str]) -> Option<(&'static str, Builder)> {
    match path {
        ["execute"] => Some(("python.execute", execute)),
        _ => None,
    }
}

/// `--code` or `--file`, at most one; without either only `--input` can carry the source.
fn execute(options: &Options) -> Dedicated {
    require(!(options.given("code") && options.given("file")))?;
    if let Some(code) = options.0.get("code").and_then(Value::as_str) {
        return Ok(Some(json!({ "source": code })));
    }
    let Some(file) = options.0.get("file").and_then(Value::as_str) else {
        return Ok(None);
    };
    let mut bytes = Vec::new();
    let read = if file == "-" {
        std::io::stdin().lock().read_to_end(&mut bytes).map(drop)
    } else {
        std::fs::read(file).map(|content| bytes = content)
    };
    read.map_err(|_| invalid())?;
    Ok(Some(json!({ "source": source_text(bytes)? })))
}

/// UTF-8 source; a leading byte order mark, as Windows editors write it, is not code.
fn source_text(bytes: Vec<u8>) -> Result<String> {
    let text = String::from_utf8(bytes).map_err(|_| invalid())?;
    Ok(match text.strip_prefix('\u{feff}') {
        Some(rest) => rest.to_string(),
        None => text,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::args::Values;

    fn build(pairs: &[(&str, &str)]) -> Dedicated {
        let values: Values = pairs
            .iter()
            .map(|(name, value)| (name.to_string(), Value::from(*value)))
            .collect();
        execute(&Options(&values))
    }

    #[test]
    fn code_becomes_the_source() {
        let input = build(&[("code", "op('/project1').name")]).unwrap();
        assert_eq!(input, Some(json!({"source": "op('/project1').name"})));
    }

    #[test]
    fn a_file_is_read_as_utf8_without_its_byte_order_mark() {
        let path = std::env::temp_dir().join(format!("td-python-{}.py", std::process::id()));
        std::fs::write(&path, "\u{feff}print('專案')\n1 + 1\n").unwrap();
        let input = build(&[("file", path.to_str().unwrap())]).unwrap();
        std::fs::remove_file(&path).unwrap();
        assert_eq!(input, Some(json!({"source": "print('專案')\n1 + 1\n"})));
    }

    #[test]
    fn code_and_file_together_or_an_unreadable_file_are_invalid() {
        let both = build(&[("code", "1"), ("file", "x.py")]);
        assert_eq!(both.unwrap_err().code, "invalid_arguments");
        let missing = build(&[("file", "no such file.py")]);
        assert_eq!(missing.unwrap_err().code, "invalid_arguments");
        assert!(source_text(vec![0xff, 0xfe]).is_err());
    }

    #[test]
    fn without_code_or_file_only_input_can_say_it() {
        assert_eq!(build(&[]).unwrap(), None);
    }
}
