"""PaddleOCR-VL로 자른 사진의 글자나 수식을 읽는다. GPU를 쓰며 사진을 저장하거나 외부로 보내지 않는다."""
import numpy as np


def is_looping(tokens):
    """글의 끝에서 같은 부분이 네 번 이어서 나왔는지 반환한다. 흐린 사진에서 모델이 같은 줄을 끝없이 반복하는 일이 있다.

    밑줄이나 빈칸처럼 글자 종류가 적은 반복은 정상으로 본다.
    """
    for size in range(4, len(tokens) // 4 + 1):
        part = tokens[-size:]
        if len(set(part)) >= 4 and all(tokens[-size * k:-size * (k - 1)] == part for k in (2, 3, 4)):
            return True
    return False


class Reader:
    """모델을 한 번 읽어 두고 사진을 한 장씩 읽는다. GPU 메모리를 약 2 GB 쓴다."""

    def __init__(self, repo):
        """Hugging Face 모델 이름을 받는다. 처음 한 번은 모델을 내려받는다."""
        import torch
        from transformers import AutoModelForImageTextToText, AutoProcessor, StoppingCriteriaList
        self.torch = torch
        self.stop, self.start = StoppingCriteriaList([self.check_loop]), 0
        self.processor = AutoProcessor.from_pretrained(repo)
        self.model = AutoModelForImageTextToText.from_pretrained(repo, dtype=torch.bfloat16).to('cuda').eval()

    def check_loop(self, tokens, scores, **_):
        """읽는 도중 같은 글이 반복되면 멈추게 한다."""
        return self.torch.tensor([is_looping(tokens[0, self.start:].tolist())], device=tokens.device)

    def read(self, image, task='OCR', length=100):
        """사진(BGR)의 (글자, 확신 0~1)을 반환한다. task는 'OCR'(글자) 또는 'Formula Recognition'(수식 LaTeX)이다.

        같은 글을 반복하면 믿을 수 없으므로 ('', 0)을 반환한다.
        """
        from PIL import Image
        message = [{'role': 'user', 'content': [
            {'type': 'image', 'image': Image.fromarray(image[:, :, ::-1])}, {'type': 'text', 'text': task + ':'}]}]
        inputs = self.processor.apply_chat_template(
            message, add_generation_prompt=True, tokenize=True, return_dict=True,
            return_tensors='pt').to('cuda', self.torch.bfloat16)
        inputs.pop('token_type_ids', None)
        self.start = inputs['input_ids'].shape[1]
        with self.torch.inference_mode():
            # 이 모델은 앞에서 계산한 것을 다시 쓰는 기능(use_cache)이 꺼져 있어, 켜지 않으면 긴 글에서 다섯 배 느리다
            result = self.model.generate(**inputs, max_new_tokens=length, do_sample=False, use_cache=True,
                                         output_scores=True, return_dict_in_generate=True, stopping_criteria=self.stop)
        tokens = result.sequences[0][self.start:]
        if is_looping(tokens.tolist()):
            return '', 0.0
        logs = [self.torch.log_softmax(score[0].float(), -1)[token].item()
                for score, token in zip(result.scores, tokens)]
        return self.processor.decode(tokens, skip_special_tokens=True).strip(), float(np.exp(np.mean(logs)))
