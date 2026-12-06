/* The multimeter's sensors: what the meter screen makes of the chip's reading when a thermocouple or a current
 * clamp / shunt is connected (analysis/meter_sensors_design.md). fw/sensor.c; the screen is fw/meter.c's. */
#ifndef SENSOR_H
#define SENSOR_H

#include <stdint.h>

enum { TC_K, TC_J, TC_T, TC_E, TC_N, TC_TYPES };  /* thermocouple types */
enum { TU_C, TU_F, TU_K };                        /* temperature units */

/* The hot junction's temperature in m C from the measured EMF in uV and the cold junction (the meter's sockets)
 * in whole C: 1, or 0 outside the type's table (-200 C .. K 1350, J 1200, T 400, E 1000, N 1300 C). */
int sen_tc_temp(unsigned type, int32_t uv, int cj_c, int32_t *mc);

/* m C -> m degrees of the unit (K = C + 273.15, F = C x 9 / 5 + 32; to the nearest, halves away from 0) */
int32_t sen_temp_out(int32_t mc, unsigned tunit);

/* The bar's top per type, in C */
extern const uint16_t SEN_TC_TOP[TC_TYPES];

/* ---- the settings: RAM2, from the file 1:/METER.TXT (fw/decode_ui.c reads and writes it) ---- */

enum { SEN_OFF, SEN_TC, SEN_CLAMP, SEN_SCALE, SEN_RTD, SEN_DB, SEN_LOOP, SEN_KINDS };   /* what is connected */
enum { AL_OFF, AL_ABOVE, AL_BELOW, AL_OUTSIDE, AL_MODES };   /* the limit alarm */
#define SEN_NUM_MAX 13                            /* characters of m, b, a limit: "-1000.123456" */
/* The settings by name: the keys of the file in their order (sensor.c), and what keypad.c edits */
enum { SK_SENSOR, SK_TC, SK_CJ, SK_UNIT, SK_MVA, SK_RTD, SK_REF, SK_MA0, SK_MA100, SK_M, SK_B, SK_SUNIT, SK_ALARM, SK_HI, SK_LO, SK_SCOPE,
       SK_HV, SK_HVDC, SK_HVAC, SK_KEYS };
/* ... and the 4-20 mA range's two ends, for the pad (no keys of the file): the loop shows m x % + b in Scale's unit
 * (Scale's m, b and unit: one sensor at a time; 1, 0 and none = the %), so its low end is b, its high end 100 m + b */
enum { SK_LOOP_LO = SK_KEYS, SK_LOOP_HI, SK_ALL };

struct sen_set {
    uint8_t  kind;                                /* SEN_* */
    uint8_t  tc;                                  /* TC_*: the thermocouple's type */
    uint8_t  cj;                                  /* its cold junction, 0 .. SEN_CJ_MAX C */
    uint8_t  tunit;                               /* TU_*: the temperature's unit */
    uint32_t uva;                                 /* the clamp / shunt: uV per A, SEN_UVA_MIN .. SEN_UVA_MAX */
    uint32_t ma0, ma100;                          /* 4-20 mA: the current of 0 % and of 100 %, uA (0 .. SEN_MA_MAX) */
    char     m[SEN_NUM_MAX + 1], b[SEN_NUM_MAX + 1];  /* Scale: m and b as they were given ("2.5", "-1.25") */
    char     su[5];                               /* ... its unit: 0 to 4 printable characters */
    uint8_t  rtd;                                 /* the RTD: 0 PT100, 1 PT1000 */
    uint8_t  ref;                                 /* dB: 0 dBm 600 Ohm, 1 50, 2 75, 3 8, 4 4 Ohm, 5 dBV */
    uint8_t  alarm;                               /* AL_* */
    char     hi[SEN_NUM_MAX + 1], lo[SEN_NUM_MAX + 1];  /* the limits, in the base unit of what is shown */
    uint8_t  scope;                               /* 1 = the reading on the scope screen in scope mode (meter.c meter_scope_*) */
    uint8_t  hv;                                  /* the high-voltage warning: 1 on (the default), 0 off (meter.c mm_hv_take) */
    uint16_t hvdc, hvac;                          /* ... its thresholds in V: DC, AC (SEN_HV_MIN .. SEN_HV_MAX) */
};

#define SEN_CJ_DEF  25u
#define SEN_CJ_MAX  50u
#define SEN_UVA_DEF 10000u                        /* 10 mV/A */
#define SEN_UVA_MIN 100u                          /* 0.1 mV/A */
#define SEN_UVA_MAX 10000000u                     /* 10 V/A */
#define SEN_MA_MAX  50000u                        /* 4-20 mA: a point is 0 .. 50 mA */
#define SEN_HV_MIN  10u                           /* the high-voltage warning's thresholds: 10 .. 1000 V, whole volts; */
#define SEN_HV_MAX  1000u                         /* by default DC 60 V and AC 30 V (the usual safe-to-touch limits) */
#define SEN_HV_DEF   1u                       /* on by default */
#define SEN_HVDC_DEF 60u
#define SEN_HVAC_DEF 30u
#define SEN_WRITE_MS 3000u                        /* a change on the scope is written this long after the last one */

extern struct sen_set sen;
extern uint8_t  sen_gen;                          /* + 1 on every change of the quantity (not of the alarm): the meter's numbers start again */
extern uint8_t  sen_dirty;                        /* 0, 1 = changed on the scope (written SEN_WRITE_MS later), 2 = by a command (next pass) */
extern uint8_t  sen_loaded;                       /* the file has been read since the start / the drive (or a change made it moot) */
extern uint8_t  sen_file;                         /* what the last read found: 0 no file, 1 a good one, 2 one with a bad value */
extern uint32_t sen_dirty_ms;

void sen_defaults(struct sen_set *s);
void sen_ready(void);                             /* before a use: RAM2 is zero after a start, which is no setting */
void sen_changed(int how);                        /* a setting has changed: to be written (how = 1 on the scope, 2 by a command) */
/* s as the settings, if it differs (how 0 = from the file, 1 = on the scope, 2 = a command: then written); sen_gen + 1
 * if the quantity differs (the sensor and its settings, Scale's m / b / unit). 1 = a change. */
int  sen_set(const struct sen_set *s, int how);
unsigned sen_text(const struct sen_set *s, char *out, unsigned size);   /* the file's text; its length */
int  sen_parse(const char *t, unsigned n, struct sen_set *s);           /* defaults, then the file: 1 if every value was good */
int  sen_command(const char *w);                  /* `:DECode SENsor <w>`: 1 if it is a command (it is then applied) */
int  sen_equal(const struct sen_set *a, const struct sen_set *b);
char *sen_words(char *p);                         /* "kind=tc type=K cj=25 tunit=C mva=10.000" */
char *sen_factor_text(char *p, uint32_t uva);     /* "10", "0.1", "66.7": mV/A, no trailing zeros */

/* Scale and the alarm (the only floating point of the patch outside analyze.c: sensor.c is built with the FPU) */
float sen_num(const char *t);                     /* a decimal text as checked by the file and the commands */
/* An RTD (IEC 60751; type 0 PT100, 1 PT1000): the temperature in m C from the resistance in mOhm: 1, or 0 outside
 * -200 .. 850 C */
int  sen_rtd_temp(unsigned type, int64_t mohm, int32_t *mc);
/* dB of an AC voltage in nV (ref: sen_set.ref): 1 and *mdb in m dB, or 0 for 0 V and below */
int  sen_db(int64_t nv, unsigned ref, int32_t *mdb);
/* 4-20 mA: a current in nA as m x % + b (the % between sen.ma0 and sen.ma100; Scale's m and b: the sensor's range), as
 * sen_scaled (res: the reading's last digit, 10^res A); 0 = the two points are the same, or 10^9 and more */
int  sen_loop(int64_t na, int res, int64_t *micro, uint8_t *dec);
/* v x 10^e (a reading in its base unit) as m x + b: micro-units of the scale's unit with dec decimals (four significant
 * digits, none finer than |m| x 10^res, the reading's last digit); 0 = 10^9 and more (OL) */
int  sen_scaled(int64_t v, int e, int res, int64_t *micro, uint8_t *dec);
int  sen_alarm(int64_t v, int e);                 /* v x 10^e (-9 <= e <= 0) against the limits of sen.alarm, exactly: 1 above the high, 2 below the low, 0 */
/* A limit for the trend's plot: 1 if it applies (hi: Above / Outside, else lo: Below / Outside), *t = the limit in the
 * trend's units (10^e x unit of the base unit each) */
int  sen_limit_trend(int hi, int e, unsigned unit, int32_t *t);
int  sen_set_limit(int hi, const char *text);    /* "Set ... = this reading": 1 if text is a limit (it is set) */
/* The keypad (keypad.c): a setting's value as the pad starts with it (mV/A and mA with no trailing zeros, "" for no
 * unit); returns the end. And a text typed on the scope, checked as the file and the commands check it: 1 = set
 * (written to the file as any change on the scope), 0 = no value for it (nothing changes). */
char *sen_key_text(unsigned k, char *p);
int  sen_key_set(unsigned k, const char *text);

#endif
