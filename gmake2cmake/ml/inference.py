import logging
import warnings
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

class ModelManager:
    """
    Manages the Machine Learning model for inference.
    Uses ONNX Runtime via Optimum for efficient local execution.
    """

    def __init__(self):
        self.model = None
        self.tokenizer = None
        self.enabled = False
        self._warned_missing_deps = False

    def load(self, model_path: str) -> bool:
        """
        Load the model from the specified path.
        Returns True if successful, False otherwise.
        """
        if not model_path or not Path(model_path).exists():
            logger.warning(f"ML model path not found: {model_path}")
            return False

        try:
            from optimum.onnxruntime import ORTModelForSeq2SeqLM
            from transformers import AutoTokenizer
        except ImportError:
            if not self._warned_missing_deps:
                logger.warning("ML dependencies missing. Install with 'pip install gmake2cmake[ml]'.")
                self._warned_missing_deps = True
            return False

        try:
            logger.info(f"Loading ML model from {model_path}...")
            self.tokenizer = AutoTokenizer.from_pretrained(model_path)
            self.model = ORTModelForSeq2SeqLM.from_pretrained(model_path)
            self.enabled = True
            logger.info("ML model loaded successfully.")
            return True
        except Exception as e:
            logger.error(f"Failed to load ML model: {e}")
            return False

    def predict_construct(self, snippet: str) -> Optional[str]:
        """
        Predict the CMake equivalent for a Make construct.
        """
        if not self.enabled:
            return None

        return self._generate(f"convert construct: {snippet}")

    def optimize_cmake(self, content: str) -> Optional[str]:
        """
        Optimize the generated CMake content.
        """
        if not self.enabled:
            return None

        return self._generate(f"optimize cmake: {content}")

    def _generate(self, input_text: str) -> Optional[str]:
        try:
            inputs = self.tokenizer(input_text, return_tensors="pt")

            # Run inference
            # We can adjust max_length and other params as needed
            outputs = self.model.generate(
                **inputs,
                max_length=512,
                num_beams=5,
                early_stopping=True
            )

            result = self.tokenizer.decode(outputs[0], skip_special_tokens=True)
            return result
        except Exception as e:
            logger.error(f"ML Inference failed: {e}")
            return None
