"""Offline QR Code Model 2 byte encoding for share links (ISO/IEC 18004).

Only error correction level L and the listed versions are needed. Printable
ASCII lets the receiver read a correctly escaped URL without an ECI header.
"""

from itertools import chain, groupby, product, zip_longest


# Version, bytes per data block, parity bytes per block, alignment centers.
# Versions are ascending so the smallest supported symbol that fits is used.
_VERSIONS = (
    (3, (55,), 15, (6, 22)),
    (5, (108,), 26, (6, 30)),
    (8, (97, 97), 24, (6, 24, 42)),
    (10, (68, 68, 69, 69), 18, (6, 28, 50)),
)
_MAX_BYTES = 271


def _data_words(payload, capacity, length_bits):
    # Byte mode, byte count, payload and the four-bit terminator. These
    # fields end on a byte boundary in the supported versions.
    bits = f'0100{len(payload):0{length_bits}b}' + ''.join(f'{byte:08b}' for byte in payload) + '0000'
    words = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    words.extend(0xEC if i % 2 == 0 else 0x11 for i in range(capacity - len(words)))
    return words


def _field_product(left, right):
    # Reed–Solomon codewords are bytes in GF(256), modulus x^8+x^4+x^3+x^2+1.
    result = 0
    while right:
        if right & 1:
            result ^= left
        left <<= 1
        if left & 256:
            left ^= 0x11D
        right >>= 1
    return result


def _divisor(degree):
    # Multiply successive factors (x + alpha^i), with alpha = 2.
    coefficients = [1]
    root = 1
    for _ in range(degree):
        extended = coefficients + [0]
        for i, coefficient in enumerate(coefficients, 1):
            extended[i] ^= _field_product(root, coefficient)
        coefficients = extended
        root = _field_product(root, 2)
    return coefficients


def _codewords(words, block_lengths, ecc_length):
    divisor = _divisor(ecc_length)
    blocks, parity = [], []
    start = 0
    for length in block_lengths:
        block = words[start:start + length]
        remainder = block + [0] * ecc_length
        # Long division of the data followed by ecc_length zeros. Only
        # the remainder is transmitted alongside the original data.
        for i in range(length):
            leading = remainder[i]
            for j, coefficient in enumerate(divisor[1:], 1):
                remainder[i + j] ^= _field_product(leading, coefficient)
        blocks.append(block)
        parity.append(remainder[length:])
        start += length
    return [word for group in (blocks, parity)
            for column in zip_longest(*group) for word in column if word is not None]


def _checked_bits(value, degree, polynomial):
    remainder = value << degree
    while remainder.bit_length() > degree:
        remainder ^= polynomial << (remainder.bit_length() - degree - 1)
    return (value << degree) | remainder


def _set_format(grid, mask):
    side = len(grid)
    encoded = _checked_bits(0b01000 | mask, 10, 0x537) ^ 0x5412  # Level L = 01.
    first = [(y, 8) for y in (0, 1, 2, 3, 4, 5, 7, 8)] + [(8, x) for x in (7, 5, 4, 3, 2, 1, 0)]
    second = [(8, side - 1 - i) for i in range(8)] + [(side - 7 + i, 8) for i in range(7)]
    for i, ((y, x), (other_y, other_x)) in enumerate(zip(first, second)):
        grid[y][x] = grid[other_y][other_x] = bool(encoded & (1 << i))
    grid[side - 8][8] = True


def _function_grid(version, centers):
    side = 4 * version + 17
    grid = [[None] * side for _ in range(side)]
    for cy, cx in ((3, 3), (3, side - 4), (side - 4, 3)):
        for dy, dx in product(range(-4, 5), repeat=2):
            y, x = cy + dy, cx + dx
            if 0 <= x < side and 0 <= y < side:
                grid[y][x] = max(abs(dy), abs(dx)) in (0, 1, 3)
    for cy, cx in product(centers, repeat=2):
        if grid[cy][cx] is None:
            for dy, dx in product(range(-2, 3), repeat=2):
                grid[cy + dy][cx + dx] = max(abs(dy), abs(dx)) != 1
    for i in range(8, side - 8):
        if grid[6][i] is None:
            grid[6][i] = i % 2 == 0
        if grid[i][6] is None:
            grid[i][6] = i % 2 == 0
    if version >= 7:
        encoded = _checked_bits(version, 12, 0x1F25)
        for i in range(18):
            y, x = i // 3, side - 11 + i % 3
            grid[y][x] = grid[x][y] = bool(encoded & (1 << i))
    _set_format(grid, 0)
    return grid


def _data_positions(grid):
    side = len(grid)
    right, up = side - 1, True
    while right > 0:
        if right == 6:
            right -= 1
        rows = range(side - 1, -1, -1) if up else range(side)
        for y in rows:
            for x in (right, right - 1):
                if grid[y][x] is None:
                    yield y, x
        right, up = right - 2, not up


# QR data masking functions, indexed by the mask number in the format bits.
_MASKS = (
    lambda y, x: (y + x) % 2 == 0,
    lambda y, x: y % 2 == 0,
    lambda y, x: x % 3 == 0,
    lambda y, x: (y + x) % 3 == 0,
    lambda y, x: (y // 2 + x // 3) % 2 == 0,
    lambda y, x: (y * x) % 2 + (y * x) % 3 == 0,
    lambda y, x: ((y * x) % 2 + (y * x) % 3) % 2 == 0,
    lambda y, x: ((y + x) % 2 + (y * x) % 3) % 2 == 0,
)


def _line_penalty(line):
    runs = (sum(1 for _ in group) for _, group in groupby(line))
    score = sum(length - 2 for length in runs if length >= 5)
    # Finder-like pattern with four light modules on either side.
    bits = '0000' + ''.join('1' if dark else '0' for dark in line) + '0000'
    return score + 40 * (bits.count('00001011101') + bits.count('10111010000'))


def _penalty(grid):
    side = len(grid)
    lines = chain(grid, zip(*grid))
    score = sum(_line_penalty(line) for line in lines)
    score += 3 * sum(
        grid[y][x] == grid[y][x + 1] == grid[y + 1][x] == grid[y + 1][x + 1]
        for y, x in product(range(side - 1), repeat=2)
    )
    modules = side * side
    dark = sum(sum(row) for row in grid)
    return score + 10 * (abs(20 * dark - 10 * modules) // modules)


def qr_matrix(text: str) -> tuple[tuple[bool, ...], ...]:
    """Encode 1–271 printable ASCII bytes (space excluded), with True for black.

    Supply the already escaped URL. The caller adds a four-module white margin.
    """
    if (not isinstance(text, str) or not 1 <= len(text) <= _MAX_BYTES
            or any(not 33 <= ord(char) <= 126 for char in text)):
        raise ValueError('QR share links require 1–271 printable ASCII bytes without spaces')
    payload = text.encode('ascii')
    for version, block_lengths, ecc_length, centers in _VERSIONS:
        capacity = sum(block_lengths)
        length_bits = 8 if version < 10 else 16
        if len(payload) <= capacity - 1 - length_bits // 8:
            break
    words = _codewords(_data_words(payload, capacity, length_bits), block_lengths, ecc_length)
    grid = _function_grid(version, centers)
    positions = list(_data_positions(grid))
    bits = [bool(word & (1 << i)) for word in words for i in range(7, -1, -1)]
    # A few QR versions have remainder modules beyond the final codeword.
    bits.extend([False] * (len(positions) - len(bits)))

    def masked(mask, invert):
        result = [row.copy() for row in grid]
        for (y, x), bit in zip(positions, bits, strict=True):
            result[y][x] = bit ^ invert(y, x)
        _set_format(result, mask)
        return result

    chosen = min((masked(mask, invert) for mask, invert in enumerate(_MASKS)), key=_penalty)
    return tuple(tuple(row) for row in chosen)
