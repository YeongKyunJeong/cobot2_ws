"""여러 문제를 동시에 처리하면서, 각자 읽을 사진을 모아 모델에 한 번에 넣는다. ROS와 OCR 모델을 직접 부르지 않는다."""
import threading
from itertools import groupby


class Together:
    """each로 일을 나누어 맡기고, 그 일들이 부르는 read를 묶어서 처리하는 객체.

    일하는 스레드가 모두 읽기를 기다릴 때 한 번에 읽으므로, 묶이는 사진이 실행할 때마다 같고 결과도 같다.
    """

    def __init__(self, read_many, size):
        """read_many는 (사진 목록, 최대 글자 수)를 받아 글 목록을 돌려주는 함수, size는 한 번에 묶을 최대 수다."""
        self.read_many, self.size = read_many, size
        self.turn = threading.Condition()
        self.waiting = []  # 읽기를 기다리는 일. 스레드마다 하나다. {order, images, length, done, texts, error}
        self.running = 0  # 일하고 있는 스레드 수
        self.mine = threading.local()  # 지금 스레드가 맡은 일의 순서

    def read(self, image, length):
        """사진 한 장을 읽은 글을 반환한다. 사진 목록을 주면 글 목록을 반환한다. each가 맡긴 일 안에서 부르면 다른 일의 사진과 함께 읽는다."""
        if not isinstance(image, list):
            return self.read([image], length)[0]
        order = getattr(self.mine, 'order', None)
        job = {'order': order, 'images': image, 'length': length, 'done': threading.Event(), 'texts': [], 'error': None}
        if order is None:
            self.serve([job], length)
        else:
            with self.turn:
                self.waiting.append(job)
                self.turn.notify_all()
        job['done'].wait()
        if job['error']:
            raise job['error']
        return job['texts']

    def each(self, work, items):
        """work(item)을 size개씩 동시에 처리해 순서대로 결과 목록을 반환한다. 하나라도 예외가 나면 새 일을 멈추고 그 예외를 낸다."""
        items = list(items)
        results, errors, orders = [None] * len(items), [], iter(range(len(items)))

        def run():
            """스레드 하나가 일이 없어질 때까지 차례로 맡는다."""
            while True:
                with self.turn:
                    self.mine.order = None if errors else next(orders, None)
                    if self.mine.order is None:
                        self.running -= 1
                        return self.turn.notify_all()
                try:
                    results[self.mine.order] = work(items[self.mine.order])
                except Exception as error:
                    errors.append(error)

        self.running = min(self.size, len(items))
        threads = [threading.Thread(target=run, daemon=True) for _ in range(self.running)]
        for thread in threads:
            thread.start()
        while True:
            with self.turn:
                self.turn.wait_for(lambda: len(self.waiting) == self.running)
                if not self.running:
                    break
                jobs, self.waiting = sorted(self.waiting, key=lambda job: (job['length'], job['order'])), []
            for length, group in groupby(jobs, key=lambda job: job['length']):
                self.serve(list(group), length)
        for thread in threads:
            thread.join()
        if errors:
            raise errors[0]
        return results

    def serve(self, jobs, length):
        """최대 글자 수가 같은 일들의 사진을 모아 size장씩 읽고, 일마다 자기 사진의 글을 나누어 준다."""
        images = [image for job in jobs for image in job['images']]
        try:
            texts = [text for start in range(0, len(images), self.size) for text in self.read_many(images[start:start + self.size], length)]
            for job in jobs:
                job['texts'], texts = texts[:len(job['images'])], texts[len(job['images']):]
        except Exception as error:
            for job in jobs:
                job['error'] = error
        for job in jobs:
            job['done'].set()
