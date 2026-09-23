"""Verify that TensorFlow can see and actually use the NVIDIA GPU.

Run this from the WSL environment after installing with `tensorflow[and-cuda]`:

    python check_gpu.py
"""

import tensorflow as tf


def main():
    print(f"TensorFlow version : {tf.__version__}")
    print(f"Built with CUDA    : {tf.test.is_built_with_cuda()}")

    gpus = tf.config.list_physical_devices("GPU")
    print(f"Visible GPUs       : {gpus if gpus else 'NONE (running on CPU)'}")
    for gpu in gpus:
        details = tf.config.experimental.get_device_details(gpu)
        print(f"  - {details.get('device_name', 'unknown')} "
              f"(compute capability: {details.get('compute_capability', 'unknown')})")

    if not gpus:
        print("\nNo GPU visible. Check that you are inside WSL2 and that the")
        print("Windows NVIDIA driver (not a Linux driver) is installed.")
        return 1

    # Prove the GPU can execute real work, not just be listed.
    with tf.device("/GPU:0"):
        a = tf.random.normal([4096, 4096])
        b = tf.matmul(a, a)
    _ = b.numpy()  # force execution and sync
    print("\nGPU matmul test    : OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
