"""PaddleOCR-VL로 자른 사진의 글자나 수식을 읽는다. GPU를 쓰며 사진을 저장하거나 외부로 보내지 않는다."""
import numpy as np


class Reader:
    """모델을 한 번 읽어 두고 사진을 한 장씩 읽는다. GPU 메모리를 약 2 GB 쓴다."""

    def __init__(self, repo):
        """Hugging Face 모델 이름을 받는다. 처음 한 번은 모델을 내려받는다."""
        import torch
        from transformers import AutoModelForImageTextToText, AutoProcessor
        self.torch = torch
        self.processor = AutoProcessor.from_pretrained(repo)
        self.model = AutoModelForImageTextToText.from_pretrained(repo, dtype=torch.bfloat16).to('cuda').eval()

    def read(self, image, task='OCR', length=100):
        """사진(BGR)의 (글자, 확신 0~1)을 반환한다. task는 'OCR'(글자) 또는 'Formula Recognition'(수식 LaTeX)이다."""
        from PIL import Image
        message = [{'role': 'user', 'content': [
            {'type': 'image', 'image': Image.fromarray(image[:, :, ::-1])}, {'type': 'text', 'text': task + ':'}]}]
        inputs = self.processor.apply_chat_template(
            message, add_generation_prompt=True, tokenize=True, return_dict=True,
            return_tensors='pt').to('cuda', self.torch.bfloat16)
        inputs.pop('token_type_ids', None)
        with self.torch.inference_mode():
            result = self.model.generate(**inputs, max_new_tokens=length, do_sample=False,
                                         output_scores=True, return_dict_in_generate=True)
        tokens = result.sequences[0][inputs['input_ids'].shape[1]:]
        logs = [self.torch.log_softmax(score[0].float(), -1)[token].item()
                for score, token in zip(result.scores, tokens)]
        return self.processor.decode(tokens, skip_special_tokens=True).strip(), float(np.exp(np.mean(logs)))
