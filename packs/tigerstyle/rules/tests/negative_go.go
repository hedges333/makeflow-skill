package tigerstylegood

const maxBatchItems uint32 = 64

type StorageHeaderGood struct {
	PayloadBytes uint32
	SequenceID   uint64
}

func fallibleStep(idx uint32) error {
	if idx > maxBatchItems {
		return nil
	}
	return nil
}

func processBatchGood(count uint32, ready bool, valid bool, state uint32) error {
	var scratch [64]byte
	if ready {
		if !valid {
			return nil
		}
	} else {
		return nil
	}
	for i := uint32(0); i < count && i < maxBatchItems; i++ {
		scratch[i] = byte(i)
		if err := fallibleStep(i); err != nil {
			return err
		}
	}
	switch state {
	case 1:
		return nil
	default:
		return nil
	}
}
