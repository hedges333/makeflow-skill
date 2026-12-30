"""Negative fixture: safe safetensors/weights_only loading and SHA-pinned downloads."""

from datasets import load_dataset
from safetensors.torch import load_file
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

PINNED_MODEL_SHA = "0123456789abcdef0123456789abcdef01234567"
PINNED_DATASET_SHA = "fedcba9876543210fedcba9876543210fedcba98"


def load_safe_artifacts(weights_path: str, safetensors_path: str) -> tuple:
  """Follows NIST SP 800-218A safe deserialization and immutable pinning rules."""
  tensors = load_file(safetensors_path)
  checkpoint = torch.load(weights_path, weights_only=True, map_location="cpu")
  model = AutoModelForCausalLM.from_pretrained(
      "org/example-model",
      revision="0123456789abcdef0123456789abcdef01234567",
      trust_remote_code=False,
  )
  tokenizer = AutoTokenizer.from_pretrained(
      "org/example-model",
      revision=PINNED_MODEL_SHA,
      trust_remote_code=False,
  )
  dataset = load_dataset(
      "org/example-dataset",
      revision=PINNED_DATASET_SHA,
      trust_remote_code=False,
  )
  return tensors, checkpoint, model, tokenizer, dataset
