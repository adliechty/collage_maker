# -*- coding: utf-8 -*-
"""
Collage maker - tool to create picture collages
Author: Delimitry
"""

import argparse
import os
import random
from PIL import Image, ImageOps

BACKGROUND = (35, 35, 35)


def load_image(path):
    """
    Open an image with its EXIF rotation applied, as RGB (or RGBA if it has transparency).
    """
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        return img.convert('RGBA' if img.has_transparency_data else 'RGB')


def split_evenly(items, count):
    """
    Split `items` into at most `count` non-empty consecutive lists of near equal length.
    """
    count = max(1, min(count, len(items)))
    size, extra = divmod(len(items), count)
    parts = []
    start = 0
    for i in range(count):
        end = start + size + (1 if i < extra else 0)
        parts.append(items[start:end])
        start = end
    return parts


def layout_collage(sizes, width, init_height, margin=2, border=0):
    """
    Arrange images with the given (width, height) `sizes` in rows that fill `width`.
    Return the collage height and a list of (left, top, right, bottom) boxes, one per image.
    """
    inner_width = width - 2 * border
    # run until a suitable arrangement of images is found
    while True:
        lines = []
        line = []
        x = 0
        for w, h in sizes:
            # when `x` goes beyond the width, start the next line
            if x > inner_width:
                lines.append(line)
                line = []
                x = 0
            # width of the image when shrunk to fit `init_height`
            x += max(1, int(w * min(1, inner_width / w, init_height / h))) + margin
            line.append((w, h))
        lines.append(line)

        # compact the lines, by reducing the `init_height`, if any has only one image
        if len(lines) > 1 and init_height > 10 and any(len(l) <= 1 for l in lines):
            init_height -= 10
        else:
            break

    boxes = []
    y = border
    for line in lines:
        # scale the line so that images and margins fill the width exactly
        available = inner_width - margin * (len(line) - 1)
        if available < len(line):
            raise ValueError('Collage width is too small for that many images')
        height = available / sum(w / h for w, h in line)
        bottom = y + max(1, round(height))
        x = border
        for w, h in line:
            right = x + height * w / h
            left = round(x)
            boxes.append((left, y, max(left + 1, round(right)), bottom))
            x = right + margin
        y = bottom + margin
    return y - margin + border, boxes


def render_collage(images, boxes, size, background=BACKGROUND):
    """
    Draw `images` (any iterable of PIL images) into `boxes` on a new image of the given `size`.
    """
    collage_image = Image.new('RGB', size, background)
    for img, (left, top, right, bottom) in zip(images, boxes):
        img = img.resize((right - left, bottom - top), Image.LANCZOS)
        # transparent areas show the background
        collage_image.paste(img, (left, top), img if img.mode == 'RGBA' else None)
    return collage_image


def make_collage(images, filename, width, init_height):
    """
    Make a collage image with a width equal to `width` from `images` and save to `filename`.
    """
    if not images:
        print('No images for collage found!')
        return False

    sizes = [load_image(path).size for path in images]
    height, boxes = layout_collage(sizes, width, init_height)
    # load the images one at a time to keep memory use low
    render_collage(map(load_image, images), boxes, (width, height)).save(filename)
    return True


def main():
    # prepare argument parser
    parse = argparse.ArgumentParser(description='Photo collage maker')
    parse.add_argument('-f', '--folder', dest='folder', help='folder with images (*.jpg, *.jpeg, *.png)', default='.')
    parse.add_argument('-o', '--output', dest='output', help='output collage image filename', default='collage.png')
    parse.add_argument('-w', '--width', dest='width', type=int, help='resulting collage image width')
    parse.add_argument('-i', '--init_height', dest='init_height', type=int, help='initial height for resize the images')
    parse.add_argument('-s', '--shuffle', action='store_true', dest='shuffle', help='enable images shuffle')
    parse.add_argument('-n', '--num_callages', dest='num_callages', type=int, help='How many calages to make total', default=1)

    args = parse.parse_args()
    if not args.width or not args.init_height:
        parse.print_help()
        exit(1)

    # get images
    files = [os.path.join(args.folder, fn) for fn in os.listdir(args.folder)]
    images = [fn for fn in files if os.path.splitext(fn)[1].lower() in ('.jpg', '.jpeg', '.png')]
    if not images:
        print('No images for making collage! Please select other directory with images!')
        exit(1)

    # shuffle images if needed
    if args.shuffle:
        random.shuffle(images)

    image_lists = split_evenly(images, args.num_callages)
    for i in range(len(image_lists)):
        print(f'Making collage {i + 1} / {len(image_lists)}...')
        res = make_collage(image_lists[i], str(i + 1) + "_" + args.output, args.width, args.init_height)
        if not res:
            print('Failed to create collage!')
            exit(1)
    print('Collage is ready!')


if __name__ == '__main__':
    main()
