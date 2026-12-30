const MAX_BATCH_ITEMS: u32 = 64;

struct PacketHeaderGood {
    payload_len_bytes: u32,
    sequence_id: u64,
}

fn fallible_write(value: u32) -> Result<u32, u32> {
    debug_assert!(value <= MAX_BATCH_ITEMS);
    Ok(value)
}

fn process_batch_good(count: u32, ready: bool, valid: bool) -> Result<u32, u32> {
    debug_assert!(count <= MAX_BATCH_ITEMS);
    let mut scratch = [0u8; 64];
    if ready {
        if !valid {
            return Err(1);
        }
    } else {
        return Err(2);
    }
    let mut total: u32 = 0;
    for idx in 0..count {
        scratch[idx as usize] = idx as u8;
        let written = fallible_write(idx)?;
        total += written;
    }
    debug_assert!(total <= MAX_BATCH_ITEMS * MAX_BATCH_ITEMS);
    Ok(total)
}
