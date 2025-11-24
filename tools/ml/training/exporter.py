#!/usr/bin/env python3
import argparse
import logging
import sys
from pathlib import Path

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

try:
    from optimum.onnxruntime import ORTModelForSeq2SeqLM
    from transformers import AutoTokenizer
except ImportError:
    logger.error("Missing required ML libraries. Please install: optimum[onnxruntime]")
    sys.exit(1)

def main():
    parser = argparse.ArgumentParser(description="Export trained CodeT5 model to ONNX")
    parser.add_argument("--model-path", required=True, help="Path to the trained model directory")
    parser.add_argument("--output-dir", default="tools/ml/models/onnx", help="Output directory for ONNX model")
    parser.add_argument("--quantize", action="store_true", help="Apply dynamic quantization")

    args = parser.parse_args()

    output_path = Path(args.output_dir)

    logger.info(f"Loading model from {args.model_path}...")

    # Export to ONNX
    model = ORTModelForSeq2SeqLM.from_pretrained(args.model_path, export=True)
    tokenizer = AutoTokenizer.from_pretrained(args.model_path)

    logger.info(f"Saving ONNX model to {output_path}...")
    model.save_pretrained(output_path)
    tokenizer.save_pretrained(output_path)

    if args.quantize:
        logger.info("Quantizing model...")
        from optimum.onnxruntime import ORTQuantizer
        from optimum.onnxruntime.configuration import AutoQuantizationConfig

        quantizer = ORTQuantizer.from_pretrained(model)
        qconfig = AutoQuantizationConfig.avx512(is_static=False, per_channel=False)

        quantized_path = output_path / "quantized"
        quantizer.quantize(save_dir=quantized_path, quantization_config=qconfig)
        logger.info(f"Quantized model saved to {quantized_path}")

    logger.info("Export complete.")

if __name__ == "__main__":
    main()
