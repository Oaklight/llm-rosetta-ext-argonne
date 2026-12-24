"""AskSage Google generate model-list hook."""

from __future__ import annotations

from ...model_utils import google_generate_model_list_transform

from ...inference import inference_error as inference_error

model_list_transform = google_generate_model_list_transform
