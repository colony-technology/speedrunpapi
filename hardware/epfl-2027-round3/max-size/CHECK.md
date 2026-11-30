# `max-size`

The four-way signed maximum and its two-bit index of `arithmetic/max.aig` (512 inputs, 130 outputs).

- SHA-256 (`max_size_2027.blif`): `b7d806a7223423dc253139b99b23b628a6718ce92290ae9f016dd6f0fc76b01b`

Command:
```sh
abc -c "read_blif max_size_2027.blif; print_stats" && \
abc -c "cec $EPFL_DIR/arithmetic/max.aig max_size_2027.blif" && \
python3 check_max.py max_size_2027.blif "$EPFL_DIR/arithmetic/max.blif" "$EPFL_DIR/arithmetic/max.aig" abc
```

Expected output:
```text
top                           : i/o =  512/  130  lat =    0  nd =   510  edge =   2552  cube =  2940  lev = 129
Networks are equivalent.  Time =     0.65 sec
{'ok': True, 'sim_4096_signed128': True, 'abc_cec_blif': True, 'abc_cec_aig': True, 'luts': 510, 'sha256': 'b7d806a7223423dc253139b99b23b628a6718ce92290ae9f016dd6f0fc76b01b'}
```
