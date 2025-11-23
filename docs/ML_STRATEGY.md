# Machine Learning Strategy for gmake2cmake

## Overview
This document outlines the strategy for integrating Machine Learning (ML) into `gmake2cmake`. The goal is to enhance the conversion process by handling unknown constructs and optimizing generated CMake code, while maintaining the reliability of the existing deterministic pipeline.

## Architecture: Hybrid Approach
We employ a **Hybrid Architecture** where the deterministic parser is the primary engine, and the ML model acts as a fallback and optimizer.

1.  **Primary Layer (Deterministic):** The existing pipeline (Parser -> Evaluator -> Emitter) handles all standard, well-defined Make constructs.
2.  **Fallback Layer (ML-Assisted):** When the `MakeEvaluator` encounters an `UnknownConstruct` that it cannot map, it queries the ML Inference Engine.
3.  **Optimization Layer (ML-Assisted):** After the `CMakeEmitter` generates the initial `CMakeLists.txt`, the ML engine reviews the code to suggest modern CMake idioms or optimizations.

## Components

### 1. Data Mining & Dataset (`tools/ml/dataset/`)
*   **Scraper:** A Python script to mine GitHub repositories that contain both `Makefile` and `CMakeLists.txt` in the same directory structure.
*   **Preprocessor:** Cleans and tokenizes the pairs.
*   **Schema:** The dataset is stored in JSONL format:
    ```json
    {"source_makefile": "<content>", "target_cmake": "<content>", "type": "pair"}
    ```

### 2. Training Pipeline (`tools/ml/training/`)
*   **Model Selection:** We target small, efficient code-generation models like **CodeT5-small** or **DistilBART**. The model must be fine-tunable on consumer hardware.
*   **Trainer:** A script using `transformers` and `pytorch` to fine-tune the model on the mined dataset.
*   **Exporter:** A script to export the trained PyTorch model to **ONNX** format for deployment.

### 3. Inference Engine (`gmake2cmake/ml/`)
*   **Runtime:** Uses `onnxruntime` to execute the model without requiring heavy deep learning frameworks in the end-user environment.
*   **ModelManager:** A class that handles loading the ONNX model and exposing methods:
    *   `predict_construct(snippet: str) -> str`: Returns a CMake snippet for a given Make construct.
    *   `optimize_cmake(content: str) -> str`: Returns an optimized version of the CMake file.

## Integration Points

### Unknown Construct Resolution
In `gmake2cmake/make/evaluator.py`:
- Identify `UnknownConstruct` events.
- If ML is enabled, pass the `raw_snippet` to `ModelManager.predict_construct()`.
- If the model returns a high-confidence prediction, inject it into the IR (potentially as a `CustomCommand` or specific CMake instruction).

### CMake Optimization
In `gmake2cmake/cli.py` or `cmake/emitter.py`:
- After the full `CMakeLists.txt` is generated in memory.
- Pass the string to `ModelManager.optimize_cmake()`.
- Write the optimized content to disk.

## Deployment
- The ML features are opt-in via `--enable-ml`.
- The ONNX model file can be distributed separately or downloaded on first use to keep the base package size small.
- Dependencies (`onnxruntime`) are optional extras (`pip install gmake2cmake[ml]`).
