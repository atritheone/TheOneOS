"""Compare resident NF4 inference before and after moving only the PLE lookup."""

import argparse
import json
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    training = root / 'development/GODDESS/training'
    sys.path.insert(0, str(training))
    from train import BASE_REVISION, generate_answer, load_model
    from peft import PeftModel
    import torch

    base = Path.home() / '.local/share/goddess-training/base' / BASE_REVISION
    tokenizer, model = load_model(base)
    model = PeftModel.from_pretrained(model, training / 'runs/e4b-goddess-02/adapter', local_files_only=True)
    embedding = next(module for name, module in model.named_modules() if name.endswith('.embed_tokens_per_layer'))
    original_device = embedding.weight.device
    prompts = json.loads((training / 'runs/e4b-goddess-02/after.json').read_text(encoding='utf-8'))
    result = {'table_bytes': embedding.weight.numel() * embedding.weight.element_size(),
              'table_dtype': str(embedding.weight.dtype), 'startup_peak_bytes': torch.cuda.max_memory_allocated()}
    for placement in ('cuda', 'cpu'):
        if placement == 'cpu':
            embedding.to('cpu')
            native_lookup = embedding.forward

            def host_lookup(indices):
                return native_lookup(indices.to('cpu')).to(original_device)

            embedding.forward = host_lookup
            torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats()
        rows = []
        for case in prompts[:8]:
            start = time.monotonic()
            answer = generate_answer(tokenizer, model, case['prompt'], max_tokens=96)
            rows.append({'case': case['family'], 'answer': answer, 'seconds': time.monotonic() - start})
        result[placement] = {'peak_allocated_bytes': torch.cuda.max_memory_allocated(), 'cases': rows}
    result['exact_responses'] = sum(a['answer'] == b['answer'] for a, b in
                                    zip(result['cuda']['cases'], result['cpu']['cases']))
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(f"Exact responses: {result['exact_responses']}/8")


if __name__ == '__main__':
    main()
