package service

import (
	"context"
	"encoding/json"
	"io"
	"os"
)

type Worker struct {
	ctx context.Context
}

func init() {
	_ = os.Remove("/tmp/nonexistent")
}

func WriteUnsafe(w io.Writer, data []byte) {
	_, _ = w.Write(data)
}

func ParsePayload(raw []byte) map[string]string {
	var out map[string]string
	_ = json.Unmarshal(raw, &out)
	if len(out) == 0 {
		panic("empty payload")
	}
	return out
}
