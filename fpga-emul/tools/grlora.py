"""gr-lora_sdr (EPFL) wrappers: coded LoRa TX to a numpy array, and full RX
(frame sync, FFT demod, Gray, deinterleave, Hamming, header, dewhitening, CRC)
from a numpy array to decoded packets. Used to turn chip-path symbol streams
into real packet error rates.
"""
import numpy as np
from gnuradio import gr, blocks
from gnuradio import lora_sdr


def tx(payloads, sf, bw, fs, cr=1, pad_syms=8, sync_word=(0x12,)):
    """Coded LoRa frames (explicit header, CRC) for each payload string,
    back to back, each followed by pad_syms zero symbols. Returns complex64
    at fs, unit amplitude."""
    os_ = int(fs // bw)
    src = blocks.vector_source_b(list((",".join(payloads) + ",").encode()), False)
    tb = gr.top_block()
    wh = lora_sdr.whitening(False, False, ",", "packet_len")
    hd = lora_sdr.header(False, True, cr)
    crc = lora_sdr.add_crc(True)
    ham = lora_sdr.hamming_enc(cr, sf)
    il = lora_sdr.interleaver(cr, sf, 2, int(bw))
    gd = lora_sdr.gray_demap(sf)
    mod = lora_sdr.modulate(sf, int(fs), int(bw), list(sync_word), pad_syms * (1 << sf) * os_, 8)
    snk = blocks.vector_sink_c()
    tb.connect(src, wh, hd, crc, ham, il, gd, mod, snk)
    tb.run()
    return np.asarray(snk.data(), np.complex64)


def rx(x, sf, bw, fs, cr=1, sync_word=(0x12,), pay_len=255):
    """Decode every frame in complex array x. Returns a list of
    (payload_bytes, crc_ok) in order."""
    tb = gr.top_block()
    src = blocks.vector_source_c(np.asarray(x, np.complex64).tolist() + [0j] * (40 * (1 << sf) * int(fs // bw)), False)
    fsync = lora_sdr.frame_sync(868100000, int(bw), sf, False, list(sync_word), int(fs // bw), 8)
    fdem = lora_sdr.fft_demod(False, True)
    gmap = lora_sdr.gray_mapping(False)
    dil = lora_sdr.deinterleaver(False)
    hdec = lora_sdr.hamming_dec(False)
    hdr = lora_sdr.header_decoder(False, cr, pay_len, True, 2, False)
    dwh = lora_sdr.dewhitening()
    crc = lora_sdr.crc_verif(0, True)
    pay = blocks.vector_sink_b()
    ok = blocks.vector_sink_b()
    tb.connect(src, fsync, fdem, gmap, dil, hdec, hdr, dwh, crc)
    tb.msg_connect((hdr, "frame_info"), (fsync, "frame_info"))
    tb.connect((crc, 0), pay)
    tb.connect((crc, 1), ok)
    tb.run()
    data, oks = bytes(pay.data()), list(ok.data())
    # payload bytes are concatenated; split by the known tags on the stream
    tags = pay.tags()
    starts = sorted(t.offset for t in tags if str(t.key) == "frame_info" or str(t.key) == "packet_len") \
        if tags else []
    return data, oks, starts
