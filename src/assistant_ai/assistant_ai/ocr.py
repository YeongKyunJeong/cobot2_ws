"""PaddleOCR-VL로 자른 사진의 글자나 수식을 읽는다. GPU를 쓰며 사진을 저장하거나 외부로 보내지 않는다."""
import numpy as np

SMALL = 168 * 168  # 번호 조각을 모델에 보여 줄 최소 크기(픽셀 수). 기본값(336*336)보다 네 배 빠르고 진짜 번호는 똑같이 읽혔다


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
        self.processor.tokenizer.padding_side = 'left'  # 길이가 다른 사진을 함께 읽을 때 글이 이어 써지게 앞을 채운다
        self.pad = self.processor.tokenizer.pad_token_id
        self.model = AutoModelForImageTextToText.from_pretrained(repo, dtype=torch.bfloat16).to('cuda').eval()

    def check_loop(self, tokens, scores, **_):
        """읽는 도중 같은 글이 반복되면 멈추게 한다."""
        return self.torch.tensor([is_looping(row) for row in tokens[:, self.start:].tolist()], device=tokens.device)

    def prepare(self, images, task, small=False):
        """사진(BGR) 목록을 모델에 넣을 값으로 바꾼다. small이면 작은 사진을 덜 키운다."""
        from PIL import Image
        messages = [[{'role': 'user', 'content': [
            {'type': 'image', 'image': Image.fromarray(image[:, :, ::-1])}, {'type': 'text', 'text': task + ':'}]}] for image in images]
        options = {'padding': True}
        if small:
            options['images_kwargs'] = {'size': {'shortest_edge': SMALL, 'longest_edge': self.processor.image_processor.size['longest_edge']}}
        inputs = self.processor.apply_chat_template(
            messages, add_generation_prompt=True, tokenize=True, return_dict=True,
            return_tensors='pt', processor_kwargs=options).to('cuda', self.torch.bfloat16)
        inputs.pop('token_type_ids', None)
        self.start = inputs['input_ids'].shape[1]
        return inputs

    def read_many(self, images, length=100, small=False):
        """사진(BGR) 목록을 한 번에 읽어 글 목록을 반환한다. 같은 글을 반복한 사진은 빈 글이다.

        GPU 메모리가 모자라면 한 장씩 다시 읽는다. small은 번호처럼 작은 조각을 빨리 읽을 때 쓴다.
        """
        if not images:
            return []
        try:
            inputs = self.prepare(images, 'OCR', small)
            with self.torch.inference_mode():
                result = self.model.generate(**inputs, max_new_tokens=length, do_sample=False, use_cache=True, stopping_criteria=self.stop)
        except self.torch.cuda.OutOfMemoryError:
            self.torch.cuda.empty_cache()
            if len(images) == 1:
                raise
            return [text for image in images for text in self.read_many([image], length, small)]
        rows = [[token for token in row if token != self.pad] for row in result[:, self.start:].tolist()]
        return ['' if is_looping(row) else self.processor.decode(row, skip_special_tokens=True).strip() for row in rows]

    def read(self, image, task='OCR', length=100):
        """사진(BGR)의 (글자, 확신 0~1)을 반환한다. task는 'OCR'(글자) 또는 'Formula Recognition'(수식 LaTeX)이다.

        같은 글을 반복하면 믿을 수 없으므로 ('', 0)을 반환한다.
        """
        inputs = self.prepare([image], task)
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
