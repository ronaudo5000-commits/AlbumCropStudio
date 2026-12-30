from PIL import Image


def load_edit_rgb_data(file_path):
    """編集用画像を元の座標系のままRGBデータとして読み込む。"""

    with Image.open(file_path) as source_image:

        with source_image.convert("RGB") as image:

            width, height = image.size

            data = image.tobytes(
                "raw",
                "RGB",
            )

    return width, height, data