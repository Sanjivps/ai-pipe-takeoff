# Bundled data for the password rules

`common_passwords.txt.gz`: the 30,000 most common passwords, one per line, most common first,
from the `passwords` frequency list of zxcvbn 4.x (Dropbox), gzip-compressed. zxcvbn built that
list from Mark Burnett's 10 million password sample, which he released into the public domain.
Read by `app/auth/passwords.py` (`common_passwords()`); nothing is downloaded at run time.

SHA-256 of the uncompressed list: `f65b16793f0d335c87bf5bb4b19bcfc457462396169080b8c11a7c6f1d8b3731`.

Licence: MIT, see `LICENSE-zxcvbn.txt` beside this file.
