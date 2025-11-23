#!/usr/bin/env python3
import os
import json
import argparse
import random
from pathlib import Path
import logging

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def preprocess_content(content):
    """
    Basic preprocessing: strip whitespace, maybe remove comments if desired (not doing that for now as they are useful context).
    """
    return content.strip()

def main():
    parser = argparse.ArgumentParser(description="Preprocess raw scraped data into JSONL datasets")
    parser.add_argument("--input-dir", default="tools/ml/data/raw", help="Input directory containing raw repo folders")
    parser.add_argument("--output-dir", default="tools/ml/data/processed", help="Output directory for JSONL files")
    parser.add_argument("--split", type=float, default=0.9, help="Train/Validation split ratio")

    args = parser.parse_args()

    input_path = Path(args.input_dir)
    output_path = Path(args.output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    pairs = []

    logger.info(f"Scanning {input_path}...")

    for repo_dir in input_path.iterdir():
        if not repo_dir.is_dir():
            continue

        makefile_path = repo_dir / "Makefile"
        cmake_path = repo_dir / "CMakeLists.txt"

        if makefile_path.exists() and cmake_path.exists():
            try:
                with open(makefile_path, "r", errors="ignore") as f:
                    makefile_content = f.read()

                with open(cmake_path, "r", errors="ignore") as f:
                    cmake_content = f.read()

                # Basic validation
                if len(makefile_content) < 10 or len(cmake_content) < 10:
                    continue

                pairs.append({
                    "source": preprocess_content(makefile_content),
                    "target": preprocess_content(cmake_content),
                    "repo": repo_dir.name
                })
            except Exception as e:
                logger.warning(f"Failed to process {repo_dir.name}: {e}")

    logger.info(f"Found {len(pairs)} valid pairs.")

    # Shuffle and split
    random.shuffle(pairs)
    split_idx = int(len(pairs) * args.split)
    train_data = pairs[:split_idx]
    val_data = pairs[split_idx:]

    # Save
    with open(output_path / "train.jsonl", "w") as f:
        for item in train_data:
            f.write(json.dumps(item) + "\n")

    with open(output_path / "val.jsonl", "w") as f:
        for item in val_data:
            f.write(json.dumps(item) + "\n")

    logger.info(f"Saved {len(train_data)} training examples and {len(val_data)} validation examples.")

if __name__ == "__main__":
    main()
