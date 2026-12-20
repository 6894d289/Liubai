# Copyright (c) 2023- Sipeed Ltd. Apache-2.0. See Apache-2.0.txt next to this file.
# Source: https://github.com/sipeed/MaixPy/blob/d56d4df988e175f5483823932a1c22bc63d44d74/examples/protocol/comm_protocol_yolov5.py#L17-L43
# Modified for offline regression tests: only struct and the two unmodified functions
# were retained. Device, live camera and transport code are intentionally omitted.
# Original decoder mismatch is preserved for tests; do not import in the application.
import struct

def encode_objs(objs):
    '''
        encode objs info to bytes body for protocol
        2B x(LE) + 2B y(LE) + 2B w(LE) + 2B h(LE) + 2B idx + 4B score(float) ...
    '''
    body = b''
    for obj in objs:
        body += struct.pack("<hhHHHf", obj.x, obj.y, obj.w, obj.h, obj.class_id, obj.score)
    return body

def decode_objs(body):
    '''
    Decode bytes body back into object information according to the specified protocol.
    Each object is encoded as 2 bytes x (signed, LE), 2 bytes y (signed, LE), 2 bytes w (unsigned, LE),
    2 bytes h (unsigned, LE), and 2 bytes class_id (unsigned, LE).
    '''
    objs = []
    i = 0
    obj_size = struct.calcsize("<hhHHH")  # Calculate the size of each object's data block

    while i < len(body):
        # Unpack the data according to the specified format
        x, y, w, h, class_id = struct.unpack_from("<hhHHH", body, i)
        objs.append({'x': x, 'y': y, 'w': w, 'h': h, 'class_id': class_id})
        i += obj_size  # Move the index to the start of the next object

    return objs
