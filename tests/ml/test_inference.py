import sys
import unittest
from unittest.mock import MagicMock, patch

# We need to ensure we can import the module even if dependencies are missing.
# The module handles missing deps gracefully, so we can just import it.
from gmake2cmake.ml import ModelManager


class TestModelManager(unittest.TestCase):
    def setUp(self):
        self.manager = ModelManager()

    def test_init(self):
        self.assertFalse(self.manager.enabled)
        self.assertIsNone(self.manager.model)

    def test_load_no_path(self):
        result = self.manager.load(None)
        self.assertFalse(result)

    def test_load_invalid_path(self):
        result = self.manager.load("/non/existent/path")
        self.assertFalse(result)

    @patch("gmake2cmake.ml.inference.Path")
    def test_load_success(self, mock_path):
        mock_path.return_value.exists.return_value = True

        # Mock the modules that will be imported locally
        mock_transformers = MagicMock()
        mock_optimum = MagicMock()

        modules = {
            "transformers": mock_transformers,
            "optimum.onnxruntime": mock_optimum,
        }

        with patch.dict(sys.modules, modules):
            result = self.manager.load("/valid/path")

            self.assertTrue(result)
            self.assertTrue(self.manager.enabled)

            # Verify imports were used
            mock_transformers.AutoTokenizer.from_pretrained.assert_called_once_with("/valid/path")
            mock_optimum.ORTModelForSeq2SeqLM.from_pretrained.assert_called_once_with("/valid/path")

    @patch("gmake2cmake.ml.inference.Path")
    def test_predict_success(self, mock_path):
        mock_path.return_value.exists.return_value = True

        mock_transformers = MagicMock()
        mock_optimum = MagicMock()

        # Setup tokens and model response
        mock_tokenizer = MagicMock()
        mock_model = MagicMock()

        mock_transformers.AutoTokenizer.from_pretrained.return_value = mock_tokenizer
        mock_optimum.ORTModelForSeq2SeqLM.from_pretrained.return_value = mock_model

        mock_tokenizer.return_value = {"input_ids": "tokens"}
        mock_model.generate.return_value = ["output_tokens"]
        mock_tokenizer.decode.return_value = "predicted_cmake"

        modules = {
            "transformers": mock_transformers,
            "optimum.onnxruntime": mock_optimum,
        }

        with patch.dict(sys.modules, modules):
            self.manager.load("/fake/path")
            result = self.manager.predict_construct("test_make")

            self.assertEqual(result, "predicted_cmake")
            # Verify call args
            # Note: tokenizer is called with return_tensors="pt"
            mock_tokenizer.assert_called_with("convert construct: test_make", return_tensors="pt")
            mock_model.generate.assert_called_once()

    @patch("gmake2cmake.ml.inference.Path")
    def test_optimize_success(self, mock_path):
        mock_path.return_value.exists.return_value = True

        mock_transformers = MagicMock()
        mock_optimum = MagicMock()

        mock_tokenizer = MagicMock()
        mock_model = MagicMock()

        mock_transformers.AutoTokenizer.from_pretrained.return_value = mock_tokenizer
        mock_optimum.ORTModelForSeq2SeqLM.from_pretrained.return_value = mock_model

        mock_tokenizer.return_value = {"input_ids": "tokens"}
        mock_model.generate.return_value = ["output_tokens"]
        mock_tokenizer.decode.return_value = "optimized_cmake"

        modules = {
            "transformers": mock_transformers,
            "optimum.onnxruntime": mock_optimum,
        }

        with patch.dict(sys.modules, modules):
            self.manager.load("/fake/path")
            result = self.manager.optimize_cmake("cmake_content")

            self.assertEqual(result, "optimized_cmake")
            mock_tokenizer.assert_called_with("optimize cmake: cmake_content", return_tensors="pt")

if __name__ == "__main__":
    unittest.main()
