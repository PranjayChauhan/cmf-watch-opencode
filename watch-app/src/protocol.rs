//! Compact ABI 1.1 JSON protocol (<= 128 bytes) for Watch <-> Bridge communication.
//! Pure `no_std`, fixed-size stack/static buffers, zero heap allocations.

use cmf_wp2_app::MSG_MAX;

pub const PING_MSG: &[u8] = br#"{"t":"ping"}"#;
pub const ABORT_MSG: &[u8] = br#"{"t":"abort"}"#;
pub const MIC_START_MSG: &[u8] = br#"{"t":"mic_start"}"#;
pub const MIC_STOP_MSG: &[u8] = br#"{"t":"mic_stop"}"#;
pub const MIC_CANCEL_MSG: &[u8] = br#"{"t":"mic_cancel"}"#;

/// Fixed-capacity UTF-8 string stored inline without a heap.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct FixedStr<const N: usize> {
    buf: [u8; N],
    len: usize,
}

impl<const N: usize> FixedStr<N> {
    pub const fn new() -> Self {
        Self { buf: [0; N], len: 0 }
    }

    #[cfg_attr(not(test), allow(dead_code))]
    pub fn from_str_trunc(s: &str) -> Self {
        let mut out = Self::new();
        out.set(s);
        out
    }

    pub fn set(&mut self, s: &str) {
        let mut n = s.len().min(N);
        while n > 0 && !s.is_char_boundary(n) {
            n -= 1;
        }
        self.buf[..n].copy_from_slice(&s.as_bytes()[..n]);
        self.len = n;
    }

    pub fn clear(&mut self) {
        self.len = 0;
    }

    pub fn append(&mut self, s: &str) {
        let avail = N.saturating_sub(self.len);
        if avail == 0 {
            return;
        }
        let mut n = s.len().min(avail);
        while n > 0 && !s.is_char_boundary(n) {
            n -= 1;
        }
        self.buf[self.len..self.len + n].copy_from_slice(&s.as_bytes()[..n]);
        self.len += n;
    }

    pub fn push_byte(&mut self, b: u8) -> bool {
        if self.len < N {
            self.buf[self.len] = b;
            self.len += 1;
            true
        } else {
            false
        }
    }

    pub fn as_str(&self) -> &str {
        core::str::from_utf8(&self.buf[..self.len]).unwrap_or("")
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum AgentState {
    Idle,
    Running,
    Done,
    Error,
}

impl AgentState {
    pub fn from_str(s: &str) -> Option<Self> {
        match s {
            "idle" => Some(Self::Idle),
            "running" => Some(Self::Running),
            "done" => Some(Self::Done),
            "error" => Some(Self::Error),
            _ => None,
        }
    }

    pub const fn label(self) -> &'static str {
        match self {
            Self::Idle => "IDLE",
            Self::Running => "RUNNING",
            Self::Done => "DONE",
            Self::Error => "ERROR",
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum HostMsg {
    Status {
        state: AgentState,
        msg: FixedStr<120>,
    },
    Perm {
        id: FixedStr<40>,
        tool: FixedStr<24>,
        msg: FixedStr<120>,
    },
    Clear {
        id: FixedStr<40>,
    },
    Draft {
        id: FixedStr<40>,
        msg: FixedStr<120>,
    },
    DraftClear {
        id: FixedStr<40>,
    },
    Result {
        idx: u8,
        total: u8,
        chunk: FixedStr<120>,
    },
}

fn encode_id_msg<'a>(
    prefix: &[u8],
    id: &str,
    suffix: &[u8],
    out: &'a mut [u8; MSG_MAX],
) -> Option<&'a [u8]> {
    let mut pos = 0usize;
    if prefix.len() + suffix.len() > MSG_MAX {
        return None;
    }
    out[pos..pos + prefix.len()].copy_from_slice(prefix);
    pos += prefix.len();

    for &b in id.as_bytes() {
        if b == b'"' || b == b'\\' {
            if pos + 2 + suffix.len() > MSG_MAX {
                return None;
            }
            out[pos] = b'\\';
            out[pos + 1] = b;
            pos += 2;
        } else if b >= 0x20 {
            if pos + 1 + suffix.len() > MSG_MAX {
                return None;
            }
            out[pos] = b;
            pos += 1;
        }
    }

    out[pos..pos + suffix.len()].copy_from_slice(suffix);
    pos += suffix.len();
    Some(&out[..pos])
}

/// Encode `{"t":"resp","id":"<id>","a":"approve|reject"}` into `out` (<= MSG_MAX bytes).
pub fn encode_resp<'a>(id: &str, approve: bool, out: &'a mut [u8; MSG_MAX]) -> Option<&'a [u8]> {
    let suffix: &[u8] = if approve {
        br#"","a":"approve"}"#
    } else {
        br#"","a":"reject"}"#
    };
    encode_id_msg(br#"{"t":"resp","id":""#, id, suffix, out)
}

/// Encode `{"t":"prompt_send","id":"<id>"}` or `{"t":"prompt_del","id":"<id>"}`.
pub fn encode_prompt_action<'a>(
    id: &str,
    send: bool,
    out: &'a mut [u8; MSG_MAX],
) -> Option<&'a [u8]> {
    let prefix: &[u8] = if send {
        br#"{"t":"prompt_send","id":""#
    } else {
        br#"{"t":"prompt_del","id":""#
    };
    encode_id_msg(prefix, id, br#""}"#, out)
}

fn skip_ws(bytes: &[u8], i: &mut usize) {
    while *i < bytes.len() && matches!(bytes[*i], b' ' | b'\t' | b'\r' | b'\n') {
        *i += 1;
    }
}

/// Parse a JSON string literal starting at `bytes[*i] == b'"'`, writing unescaped UTF-8 into `dst`.
fn parse_json_str<const N: usize>(bytes: &[u8], i: &mut usize, dst: &mut FixedStr<N>) -> bool {
    if *i >= bytes.len() || bytes[*i] != b'"' {
        return false;
    }
    *i += 1;
    dst.len = 0;
    while *i < bytes.len() {
        let b = bytes[*i];
        *i += 1;
        if b == b'"' {
            while dst.len > 0 && core::str::from_utf8(&dst.buf[..dst.len]).is_err() {
                dst.len -= 1;
            }
            return true;
        }
        if b == b'\\' {
            if *i >= bytes.len() {
                return false;
            }
            let esc = bytes[*i];
            *i += 1;
            let decoded = match esc {
                b'"' => b'"',
                b'\\' => b'\\',
                b'/' => b'/',
                b'n' => b' ',
                b'r' => b' ',
                b't' => b' ',
                b'u' => {
                    if *i + 4 > bytes.len() {
                        return false;
                    }
                    *i += 4;
                    b'?'
                }
                _ => esc,
            };
            let _ = dst.push_byte(decoded);
        } else {
            let _ = dst.push_byte(b);
        }
    }
    false
}

/// Skip an arbitrary non-string JSON scalar value (number, bool, null) up to `,` or `}`.
fn skip_json_scalar(bytes: &[u8], i: &mut usize) -> bool {
    let start = *i;
    while *i < bytes.len() && !matches!(bytes[*i], b',' | b'}' | b' ' | b'\t' | b'\r' | b'\n') {
        *i += 1;
    }
    *i > start
}

fn parse_json_u8(bytes: &[u8], i: &mut usize) -> Option<u8> {
    let start = *i;
    let mut val: u16 = 0;
    while *i < bytes.len() && bytes[*i].is_ascii_digit() {
        val = val.saturating_mul(10).saturating_add((bytes[*i] - b'0') as u16);
        *i += 1;
    }
    if *i == start || val > 255 {
        None
    } else {
        Some(val as u8)
    }
}

/// Decode a compact JSON Host -> Watch message (`status`, `perm`, `clear`, `draft`, `draft_clear`, `res`).
pub fn decode_host_msg(raw: &[u8]) -> Option<HostMsg> {
    if raw.is_empty() || raw.len() > MSG_MAX {
        return None;
    }
    let mut i = 0usize;
    skip_ws(raw, &mut i);
    if i >= raw.len() || raw[i] != b'{' {
        return None;
    }
    i += 1;

    let mut kind = FixedStr::<16>::new();
    let mut status_str = FixedStr::<16>::new();
    let mut id = FixedStr::<40>::new();
    let mut tool = FixedStr::<24>::new();
    let mut msg = FixedStr::<120>::new();
    let mut idx_val: Option<u8> = None;
    let mut total_val: Option<u8> = None;
    let mut key = FixedStr::<16>::new();
    let mut scratch = FixedStr::<120>::new();

    loop {
        skip_ws(raw, &mut i);
        if i >= raw.len() {
            return None;
        }
        if raw[i] == b'}' {
            break;
        }
        if !parse_json_str(raw, &mut i, &mut key) {
            return None;
        }
        skip_ws(raw, &mut i);
        if i >= raw.len() || raw[i] != b':' {
            return None;
        }
        i += 1;
        skip_ws(raw, &mut i);
        if i >= raw.len() {
            return None;
        }
        if raw[i] == b'"' {
            match key.as_str() {
                "t" => {
                    if !parse_json_str(raw, &mut i, &mut kind) {
                        return None;
                    }
                }
                "s" => {
                    if !parse_json_str(raw, &mut i, &mut status_str) {
                        return None;
                    }
                }
                "id" => {
                    if !parse_json_str(raw, &mut i, &mut id) {
                        return None;
                    }
                }
                "tool" => {
                    if !parse_json_str(raw, &mut i, &mut tool) {
                        return None;
                    }
                }
                "m" => {
                    if !parse_json_str(raw, &mut i, &mut msg) {
                        return None;
                    }
                }
                _ => {
                    if !parse_json_str(raw, &mut i, &mut scratch) {
                        return None;
                    }
                }
            }
        } else if key.as_str() == "i" {
            idx_val = Some(parse_json_u8(raw, &mut i)?);
        } else if key.as_str() == "n" {
            total_val = Some(parse_json_u8(raw, &mut i)?);
        } else if !skip_json_scalar(raw, &mut i) {
            return None;
        }

        skip_ws(raw, &mut i);
        if i < raw.len() && raw[i] == b',' {
            i += 1;
            continue;
        }
        if i < raw.len() && raw[i] == b'}' {
            break;
        }
        return None;
    }

    match kind.as_str() {
        "status" => {
            let state = AgentState::from_str(status_str.as_str())?;
            Some(HostMsg::Status { state, msg })
        }
        "perm" => {
            if id.is_empty() {
                return None;
            }
            if tool.is_empty() {
                tool.set("tool");
            }
            Some(HostMsg::Perm { id, tool, msg })
        }
        "clear" => Some(HostMsg::Clear { id }),
        "draft" => {
            if id.is_empty() {
                return None;
            }
            Some(HostMsg::Draft { id, msg })
        }
        "draft_clear" => Some(HostMsg::DraftClear { id }),
        "res" => {
            let idx = idx_val.unwrap_or(0);
            let total = total_val.unwrap_or(1).max(1);
            Some(HostMsg::Result {
                idx,
                total,
                chunk: msg,
            })
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decode_status_variants() {
        let m = decode_host_msg(br#"{"t":"status","s":"idle","m":"Ready"}"#).unwrap();
        assert_eq!(
            m,
            HostMsg::Status {
                state: AgentState::Idle,
                msg: FixedStr::from_str_trunc("Ready"),
            }
        );

        let m2 = decode_host_msg(br#"{"m":"Working","s":"running","t":"status"}"#).unwrap();
        assert_eq!(
            m2,
            HostMsg::Status {
                state: AgentState::Running,
                msg: FixedStr::from_str_trunc("Working"),
            }
        );

        assert!(matches!(
            decode_host_msg(br#"{"t":"status","s":"done","m":"OK"}"#),
            Some(HostMsg::Status { state: AgentState::Done, .. })
        ));
        assert!(matches!(
            decode_host_msg(br#"{"t":"status","s":"error","m":"Boom"}"#),
            Some(HostMsg::Status { state: AgentState::Error, .. })
        ));
    }

    #[test]
    fn decode_perm_clear_and_draft_messages() {
        let perm = decode_host_msg(
            br#"{"t":"perm","id":"perm_123","tool":"bash","m":"Run \"pytest\"?"}"#,
        )
        .unwrap();
        assert_eq!(
            perm,
            HostMsg::Perm {
                id: FixedStr::from_str_trunc("perm_123"),
                tool: FixedStr::from_str_trunc("bash"),
                msg: FixedStr::from_str_trunc("Run \"pytest\"?"),
            }
        );

        let clear = decode_host_msg(br#"{"t":"clear","id":"perm_123"}"#).unwrap();
        assert_eq!(
            clear,
            HostMsg::Clear {
                id: FixedStr::from_str_trunc("perm_123"),
            }
        );

        let draft = decode_host_msg(br#"{"t":"draft","id":"d_1","m":"Fix the tests"}"#).unwrap();
        assert_eq!(
            draft,
            HostMsg::Draft {
                id: FixedStr::from_str_trunc("d_1"),
                msg: FixedStr::from_str_trunc("Fix the tests"),
            }
        );

        let d_clear = decode_host_msg(br#"{"t":"draft_clear","id":"d_1"}"#).unwrap();
        assert_eq!(
            d_clear,
            HostMsg::DraftClear {
                id: FixedStr::from_str_trunc("d_1"),
            }
        );
    }

    #[test]
    fn encode_watch_responses_within_abi_1_1_limit() {
        let mut buf = [0u8; MSG_MAX];
        let approve = encode_resp("perm_123", true, &mut buf).unwrap();
        assert_eq!(approve, br#"{"t":"resp","id":"perm_123","a":"approve"}"#);
        assert!(approve.len() <= MSG_MAX);

        let reject = encode_resp("perm_123", false, &mut buf).unwrap();
        assert_eq!(reject, br#"{"t":"resp","id":"perm_123","a":"reject"}"#);
        assert!(reject.len() <= MSG_MAX);

        let send_p = encode_prompt_action("d_1", true, &mut buf).unwrap();
        assert_eq!(send_p, br#"{"t":"prompt_send","id":"d_1"}"#);

        let del_p = encode_prompt_action("d_1", false, &mut buf).unwrap();
        assert_eq!(del_p, br#"{"t":"prompt_del","id":"d_1"}"#);

        assert_eq!(PING_MSG, br#"{"t":"ping"}"#);
        assert_eq!(ABORT_MSG, br#"{"t":"abort"}"#);
        assert_eq!(MIC_START_MSG, br#"{"t":"mic_start"}"#);
        assert_eq!(MIC_STOP_MSG, br#"{"t":"mic_stop"}"#);
        assert_eq!(MIC_CANCEL_MSG, br#"{"t":"mic_cancel"}"#);
    }

    #[test]
    fn rejects_invalid_or_oversized_messages() {
        assert_eq!(decode_host_msg(b""), None);
        assert_eq!(decode_host_msg(b"not json"), None);
        assert_eq!(decode_host_msg(br#"{"t":"perm","tool":"bash"}"#), None);
        assert_eq!(decode_host_msg(br#"{"t":"draft","m":"hi"}"#), None);
        assert_eq!(decode_host_msg(br#"{"t":"status","s":"bogus","m":"x"}"#), None);
        let too_long = [b'a'; MSG_MAX + 1];
        assert_eq!(decode_host_msg(&too_long), None);
    }
}
