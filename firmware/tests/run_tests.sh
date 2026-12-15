#!/bin/sh
# Membangun dan menjalankan uji logika D1 di PC (C++11, peringatan sebagai kesalahan, ASan + UBSan).
set -e
cd "$(dirname "$0")"
g++ -std=c++11 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined -fno-sanitize-recover=all \
    host_test.cpp -o /tmp/dl_host_test
/tmp/dl_host_test
