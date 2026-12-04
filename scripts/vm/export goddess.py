"""Merge the pilot's text adapter into its original checkpoint for GGUF export."""

import argparse
import json
from pathlib import Path
import shutil
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('The output directory must be new.')
    root = Path(__file__).resolve().parents[2]
    training = root / 'development/GODDESS/training'
    sys.path.insert(0, str(training))
    from train import BASE_REVISION
    import torch
    from peft import PeftModel
    from transformers import AutoConfig, AutoModelForMultimodalLM, AutoTokenizer

    torch.set_num_threads(8)
    base = Path.home() / '.local/share/goddess-training/base' / BASE_REVISION
    adapter = training / 'runs/e4b-goddess-02/adapter'
    config = AutoConfig.from_pretrained(base, local_files_only=True)
    config.vision_config = None
    config.audio_config = None
    model = AutoModelForMultimodalLM.from_pretrained(
        base, config=config, local_files_only=True, dtype=torch.bfloat16, device_map={'': 'cpu'},
    )
    tokenizer = AutoTokenizer.from_pretrained(base, local_files_only=True)
    model = PeftModel.from_pretrained(model, adapter, local_files_only=True).eval()
    inputs = tokenizer('The current tier in Brick is', return_tensors='pt')
    with torch.inference_mode():
        before = model(**inputs, logits_to_keep=1, use_cache=False).logits.float()
        merged = model.merge_and_unload(safe_merge=True)
        after = merged(**inputs, logits_to_keep=1, use_cache=False).logits.float()
    metrics = {
        'base_revision': BASE_REVISION, 'adapter': adapter.name,
        'same_first_token': int(before.argmax()) == int(after.argmax()),
        'max_abs_logit_delta': float((before - after).abs().max()),
        'mean_abs_logit_delta': float((before - after).abs().mean()),
    }
    if not torch.isfinite(after).all():
        raise RuntimeError('Merged checkpoint produced nonfinite logits.')
    print(json.dumps(metrics), flush=True)
    merged.save_pretrained(args.output, safe_serialization=True, max_shard_size='4GB')
    tokenizer.save_pretrained(args.output)
    shutil.copyfile(base / 'chat_template.jinja', args.output / 'chat_template.jinja')
    (args.output / 'merge-check.json').write_text(json.dumps(metrics, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
