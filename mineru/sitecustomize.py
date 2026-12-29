"""Python 启动时自动加载：关掉 ONNX Runtime 的 CPU 内存池。

内存池只增不减，版面、文字行的尺寸又各不相同，连续处理文档时会越积越高。
关掉以后每次推理完就把内存还给系统。只改会话选项，不改 MinerU 的代码。
"""
import sys


class _Hook:
    def find_spec(self, name, path=None, target=None):
        if name != "onnxruntime":
            return None
        sys.meta_path.remove(self)
        import onnxruntime as ort

        init = ort.InferenceSession.__init__

        def patched(self, path_or_bytes, sess_options=None, *args, **kwargs):
            if sess_options is None:
                sess_options = ort.SessionOptions()
            sess_options.enable_cpu_mem_arena = False
            sess_options.enable_mem_pattern = False
            init(self, path_or_bytes, sess_options, *args, **kwargs)

        ort.InferenceSession.__init__ = patched
        return sys.modules["onnxruntime"].__spec__


sys.meta_path.insert(0, _Hook())
