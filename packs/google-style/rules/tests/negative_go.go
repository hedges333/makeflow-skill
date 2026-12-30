package service

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
)

type Worker struct {
	Name string
}

func NewWorker(name string) *Worker {
	return &Worker{Name: name}
}

func (w *Worker) ParsePayload(ctx context.Context, raw []byte) (map[string]string, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	var out map[string]string
	if err := json.Unmarshal(raw, &out); err != nil {
		return nil, fmt.Errorf("parse payload: %w", err)
	}
	if len(out) == 0 {
		return nil, errors.New("empty payload")
	}
	return out, nil
}
