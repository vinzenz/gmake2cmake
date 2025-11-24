#!/usr/bin/env python3
import argparse
import logging
import sys
from pathlib import Path

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

try:
    import torch
    from datasets import load_dataset
    from transformers import (
        AutoModelForSeq2SeqLM,
        AutoTokenizer,
        DataCollatorForSeq2Seq,
        Seq2SeqTrainer,
        Seq2SeqTrainingArguments,
    )
except ImportError:
    logger.error("Missing required ML libraries. Please install: torch transformers datasets")
    sys.exit(1)

def main():
    parser = argparse.ArgumentParser(description="Fine-tune a CodeT5 model for Makefile to CMake conversion")
    parser.add_argument("--data-dir", required=True, help="Directory containing train.jsonl and val.jsonl")
    parser.add_argument("--output-dir", default="tools/ml/models/checkpoints", help="Output directory for checkpoints")
    parser.add_argument("--model-name", default="Salesforce/codet5-small", help="Base model name")
    parser.add_argument("--epochs", type=int, default=3, help="Number of training epochs")
    parser.add_argument("--batch-size", type=int, default=8, help="Training batch size")
    parser.add_argument("--lr", type=float, default=2e-5, help="Learning rate")

    args = parser.parse_args()

    logger.info(f"Loading dataset from {args.data_dir}...")
    data_files = {
        "train": str(Path(args.data_dir) / "train.jsonl"),
        "validation": str(Path(args.data_dir) / "val.jsonl")
    }
    dataset = load_dataset("json", data_files=data_files)

    logger.info(f"Loading tokenizer and model: {args.model_name}...")
    tokenizer = AutoTokenizer.from_pretrained(args.model_name)
    model = AutoModelForSeq2SeqLM.from_pretrained(args.model_name)

    # Preprocessing
    max_input_length = 512
    max_target_length = 512

    def preprocess_function(examples):
        inputs = ["convert makefile to cmake: " + ex for ex in examples["source"]]
        model_inputs = tokenizer(inputs, max_length=max_input_length, truncation=True)

        labels = tokenizer(examples["target"], max_length=max_target_length, truncation=True)
        model_inputs["labels"] = labels["input_ids"]
        return model_inputs

    tokenized_datasets = dataset.map(preprocess_function, batched=True)

    # Training Arguments
    training_args = Seq2SeqTrainingArguments(
        output_dir=args.output_dir,
        evaluation_strategy="epoch",
        learning_rate=args.lr,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        weight_decay=0.01,
        save_total_limit=3,
        num_train_epochs=args.epochs,
        predict_with_generate=True,
        fp16=torch.cuda.is_available(),
        logging_dir=f"{args.output_dir}/logs",
    )

    data_collator = DataCollatorForSeq2Seq(tokenizer, model=model)

    trainer = Seq2SeqTrainer(
        model=model,
        args=training_args,
        train_dataset=tokenized_datasets["train"],
        eval_dataset=tokenized_datasets["validation"],
        data_collator=data_collator,
        tokenizer=tokenizer,
    )

    logger.info("Starting training...")
    trainer.train()

    logger.info("Saving final model...")
    final_path = Path(args.output_dir) / "final_model"
    trainer.save_model(str(final_path))
    tokenizer.save_pretrained(str(final_path))
    logger.info(f"Model saved to {final_path}")

if __name__ == "__main__":
    main()
