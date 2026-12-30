package tigerstylebad

type StorageHeaderBad struct {
	PayloadBytes int
}

func spinForeverBad() {
	for {
		break
	}
}

func allocInLoopBad(count uint32) {
	for i := uint32(0); i < count; i++ {
		buf := make([]byte, 64)
		_ = buf
	}
}

func recurseBad(n uint32) uint32 {
	if n == 0 {
		return 0
	}
	return recurseBad(n - 1)
}

func fallibleStep() error {
	return nil
}

func branchAndIgnoreBad(ready bool, valid bool, state uint32) {
	if !(ready && valid) {
		return
	}
	_ = fallibleStep()
	switch state {
	case 1:
		fallthrough
	default:
		return
	}
}
