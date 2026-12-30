struct PacketHeaderBad {
    payload_len: usize,
}

fn spin_forever_bad() {
    loop {
        break;
    }
}

fn alloc_in_loop_bad(count: u32) {
    for _i in 0..count {
        let _buf: Vec<u8> = Vec::new();
    }
}

fn recurse_bad(n: u32) -> u32 {
    if n == 0 {
        return 0;
    }
    recurse_bad(n - 1)
}

fn fallible_write() -> Result<(), u32> {
    Ok(())
}

fn branch_and_discard_bad(ready: bool, valid: bool) {
    if !(ready && valid) {
        return;
    }
    let _ = fallible_write();
}
