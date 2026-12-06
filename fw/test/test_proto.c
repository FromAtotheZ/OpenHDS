/* Host test for fw/proto.c:  test_proto <i2c|spi|can|ws2812|ir> file.bin [rate_hz] [spb]
 * Thresholds at 0 (synthetic +-40 signals); prints the event list in the overlay notation. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "proto.h"
#include "packets.h"

static void put(int c)
{
    putchar(c);
}

static int8_t buf[1 << 20];
static dec_t d;
static proto_t p;

int main(int argc, char **argv)
{
    static const char *names[] = {"dmx", "uart", "lin", "i2c", "spi", "can", "ws2812", "ir", "modbus"};
    _Static_assert(sizeof names / sizeof names[0] == P_COUNT, "a name for every P_* of proto.h");
    int proto = -1;
    for (int i = 0; i < P_COUNT; i++)
        if (argc > 1 && !strcmp(argv[1], names[i]))
            proto = i;
    FILE *fp = argc > 2 ? fopen(argv[2], "rb") : NULL;
    if (proto < 0 || !fp)
        return 2;
    int n = (int)fread(buf, 1, sizeof buf, fp);
    fclose(fp);
    uint32_t rate = argc > 3 ? (uint32_t)atol(argv[3]) : 1000000;
    uint16_t spb = argc > 4 ? (uint16_t)(atof(argv[4]) * 256) : 0;
    dec_init(&d, 0, 0x100, 8, 1);
    proto_init(&p, proto, rate, spb);
    if (proto_channels(proto) == 2)
        for (int i = 0; i + 1 < n; i += 2)
            proto_feed2(&p, proto, &d, buf[i] > 0, buf[i + 1] > 0);
    else
        for (int i = 0; i < n; i++)
            proto_feed1(&p, proto, &d, buf[i] > 0);
    proto_finish(&p, proto, &d);
    printf("%s: %d events: ", names[proto], d.nev);
    for (int i = 0; i < d.nev; i++) {
        unsigned t = dec_type(&d, i);
        if (t == EV_BREAK)
            printf("BRK(%u) ", d.val[i]);
        else if (t == EV_MAB)
            printf("MAB(%u) ", d.val[i]);
        else
            printf("%02X%s ", d.val[i], t == EV_BYTE_ERR ? "!" : "");
    }
    printf("\n");
    pkt_proto(proto);
    for (unsigned k = 0; k < pkt_count(&d); k++) {
        pkt_t pk;
        pkt_get(&d, k, &pk);
        for (unsigned pg = 0; pg < pkt_pages(&d, &pk, VIEW_AUTO); pg++)
            for (unsigned l = 0; l < 4; l++) {
                char line[PKT_LINE];
                if (pkt_line(&d, k, pg, VIEW_AUTO, l, line))
                    printf("  | %s\n", line);
            }
        printf("  serial: ");
        pkt_emit(&d, k, put);
        printf("\n");
    }
    return 0;
}
