"""Positive fixture: unsafe model deserialization, unpinned downloads, and trust_remote_code."""

import pickle
import torch
from datasets import load_dataset
from transformers import AutoModelForCausalLM, AutoTokenizer


def load_unsafe_artifacts(weights_path: str) -> tuple:
  """Intentionally triggers NIST SP 800-218A model and dataset loading rules."""
  checkpoint = torch.load(weights_path, weights_only=False)
  with open(weights_path, "rb") as handle:
    legacy_blob = pickle.load(handle)
  model = AutoModelForCausalLM.from_pretrained("org/example-model")
  tokenizer = AutoTokenizer.from_pretrained(
      "org/example-model",
      revision="main",
      trust_remote_code=True,
  )
  dataset = load_dataset("org/example-dataset", split="train")
  return checkpoint, legacy_blob, model, tokenizer, dataset
