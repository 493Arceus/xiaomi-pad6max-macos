#include <fcntl.h>
#include <openssl/evp.h>
#include <openssl/sha.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
#ifdef __linux__
#include <linux/fs.h>
#endif

typedef struct {
    const uint8_t *hashes;
    uint64_t image_bytes;
    uint64_t block_count;
    uint64_t generation;
    uint8_t volume_uuid[16];
    uint8_t image_sha256[32];
} vr_view_t;

extern int vr_host_open(const void *encoded, size_t len, const void *anchor, uint64_t min_gen, vr_view_t *out);
extern int vr_host_block(const vr_view_t *view, uint64_t index, const void *data, size_t len);

static void put_le32(uint8_t *p, uint32_t v) {
    p[0] = v & 0xff; p[1] = (v >> 8) & 0xff; p[2] = (v >> 16) & 0xff; p[3] = (v >> 24) & 0xff;
}
static void put_le64(uint8_t *p, uint64_t v) {
    for (int i = 0; i < 8; i++) p[i] = (uint8_t)((v >> (8 * i)) & 0xff);
}
static int parse_uuid(const char *s, uint8_t out[16]) {
    unsigned int b[16];
    if (sscanf(s, "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
               &b[0],&b[1],&b[2],&b[3],&b[4],&b[5],&b[6],&b[7],
               &b[8],&b[9],&b[10],&b[11],&b[12],&b[13],&b[14],&b[15]) != 16) return -1;
    for (int i = 0; i < 16; i++) out[i] = (uint8_t)b[i];
    return 0;
}

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    const size_t CHUNK = 16 * 1024 * 1024;
    uint8_t *buf = malloc(CHUNK);
    if (!buf) return 3;

    if (strcmp(argv[1], "hash") == 0) {
        /* hash <image> <trusted_key> <uuid> <gen> <out_hashes> <out_header> */
        if (argc != 8) return 2;
        const char *img_path = argv[2], *key_path = argv[3], *uuid_str = argv[4];
        uint64_t gen = strtoull(argv[5], NULL, 10);
        const char *hashes_path = argv[6], *hdr_path = argv[7];

        struct stat st;
        if (stat(img_path, &st) != 0) { perror("stat"); return 4; }
        uint64_t img_bytes = (uint64_t)st.st_size;
#ifdef BLKGETSIZE64
        if (S_ISBLK(st.st_mode)) {
            int bfd = open(img_path, O_RDONLY);
            if (bfd < 0 || ioctl(bfd, BLKGETSIZE64, &img_bytes) != 0) {
                perror("BLKGETSIZE64");
                if (bfd >= 0) close(bfd);
                return 4;
            }
            close(bfd);
        }
#endif
        if (img_bytes == 0) { fprintf(stderr, "empty input image: %s\n", img_path); return 4; }
        uint64_t blocks = (img_bytes + 4095) / 4096;

        uint8_t anchor[395];
        FILE *kf = fopen(key_path, "rb");
        if (!kf || fread(anchor, 1, 395, kf) != 395) { fprintf(stderr, "bad key\n"); return 5; }
        fclose(kf);
        uint8_t key_sha[32];
        SHA256(anchor, 395, key_sha);

        uint8_t vol_uuid[16];
        if (parse_uuid(uuid_str, vol_uuid) != 0) { fprintf(stderr, "bad uuid\n"); return 6; }

        FILE *inf = fopen(img_path, "rb");
        FILE *outf = fopen(hashes_path, "wb");
        if (!inf || !outf) { perror("fopen"); return 7; }

        EVP_MD_CTX *img_ctx = EVP_MD_CTX_new();
        EVP_MD_CTX *tbl_ctx = EVP_MD_CTX_new();
        EVP_MD_CTX *blk_ctx = EVP_MD_CTX_new();
        const EVP_MD *md = EVP_sha256();
        EVP_DigestInit_ex(img_ctx, md, NULL);
        EVP_DigestInit_ex(tbl_ctx, md, NULL);

        uint8_t *hbuf = malloc((CHUNK / 4096) * 32);
        uint64_t count = 0;
        size_t n;
        while ((n = fread(buf, 1, CHUNK, inf)) > 0) {
            EVP_DigestUpdate(img_ctx, buf, n);
            size_t hpos = 0;
            for (size_t off = 0; off < n; off += 4096) {
                size_t blen = (n - off < 4096) ? (n - off) : 4096;
                unsigned int dlen = 32;
                EVP_DigestInit_ex(blk_ctx, md, NULL);
                EVP_DigestUpdate(blk_ctx, buf + off, blen);
                EVP_DigestFinal_ex(blk_ctx, hbuf + hpos, &dlen);
                hpos += 32;
                count++;
            }
            EVP_DigestUpdate(tbl_ctx, hbuf, hpos);
            if (fwrite(hbuf, 1, hpos, outf) != hpos) { perror("fwrite"); return 8; }
        }
        fclose(inf);
        fclose(outf);
        free(hbuf);

        uint8_t img_sha[32], tbl_sha[32];
        unsigned int dl = 32;
        EVP_DigestFinal_ex(img_ctx, img_sha, &dl);
        EVP_DigestFinal_ex(tbl_ctx, tbl_sha, &dl);
        EVP_MD_CTX_free(img_ctx); EVP_MD_CTX_free(tbl_ctx); EVP_MD_CTX_free(blk_ctx);

        if (count != blocks) { fprintf(stderr, "block count mismatch\n"); return 9; }

        uint8_t hdr[160];
        memset(hdr, 0, sizeof(hdr));
        memcpy(hdr, "VROOT01\0", 8);
        put_le32(hdr + 8, 1);
        put_le32(hdr + 12, 160);
        put_le32(hdr + 16, 4096);
        put_le32(hdr + 20, 0);
        put_le64(hdr + 24, img_bytes);
        put_le64(hdr + 32, blocks);
        memcpy(hdr + 40, vol_uuid, 16);
        memcpy(hdr + 56, img_sha, 32);
        memcpy(hdr + 88, tbl_sha, 32);
        memcpy(hdr + 120, key_sha, 32);
        put_le64(hdr + 152, gen);

        FILE *hf = fopen(hdr_path, "wb");
        if (!hf || fwrite(hdr, 1, 160, hf) != 160) { perror("write hdr"); return 10; }
        fclose(hf);

        printf("HASH_OK bytes=%llu blocks=%llu sha256=", (unsigned long long)img_bytes, (unsigned long long)blocks);
        for (int i = 0; i < 32; i++) printf("%02x", img_sha[i]);
        printf("\n");
        free(buf);
        return 0;
    } else if (strcmp(argv[1], "verify") == 0) {
        /* verify <image> <signed_header_544> <hashes_bin> <trusted_key> <gen> */
        if (argc != 7) return 2;
        const char *img_path = argv[2], *shdr_path = argv[3], *hashes_path = argv[4], *key_path = argv[5];
        uint64_t gen = strtoull(argv[6], NULL, 10);

        struct stat hst;
        if (stat(hashes_path, &hst) != 0) { perror("stat hashes"); return 11; }
        size_t tbl_len = (size_t)hst.st_size;
        size_t env_len = 544 + tbl_len;
        uint8_t *env = malloc(env_len);
        if (!env) return 12;

        FILE *sf = fopen(shdr_path, "rb");
        if (!sf || fread(env, 1, 544, sf) != 544) { fprintf(stderr, "bad shdr\n"); return 13; }
        fclose(sf);
        FILE *tf = fopen(hashes_path, "rb");
        if (!tf || fread(env + 544, 1, tbl_len, tf) != tbl_len) { fprintf(stderr, "bad hashes\n"); return 14; }
        fclose(tf);

        uint8_t anchor[395];
        FILE *kf = fopen(key_path, "rb");
        if (!kf || fread(anchor, 1, 395, kf) != 395) { fprintf(stderr, "bad key\n"); return 15; }
        fclose(kf);

        vr_view_t view;
        memset(&view, 0, sizeof(view));
        int rc = vr_host_open(env, env_len, anchor, gen, &view);
        if (rc != 0) { fprintf(stderr, "vr_host_open failed: %d\n", rc); return 16; }

        FILE *inf = fopen(img_path, "rb");
        if (!inf) { perror("fopen img"); return 17; }
        uint64_t idx = 0;
        size_t n;
        while ((n = fread(buf, 1, CHUNK, inf)) > 0) {
            for (size_t off = 0; off < n; off += 4096) {
                size_t blen = (n - off < 4096) ? (n - off) : 4096;
                rc = vr_host_block(&view, idx, buf + off, blen);
                if (rc != 0) { fprintf(stderr, "vr_host_block failed at %llu (rc=%d)\n", (unsigned long long)idx, rc); return 18; }
                idx++;
            }
        }
        fclose(inf);
        if (idx != view.block_count) { fprintf(stderr, "verified count mismatch\n"); return 19; }
        printf("VERIFY_OK blocks=%llu bytes=%llu\n", (unsigned long long)idx, (unsigned long long)view.image_bytes);
        free(env);
        free(buf);
        return 0;
    }
    return 2;
}
