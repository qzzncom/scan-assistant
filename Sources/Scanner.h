#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
typedef struct ScanSession ScanSession;
// Main thread only. The returned view and JSON are borrowed. Consume the JSON
// before the next event. Destroy the session only after detaching the view.
ScanSession * _Nonnull scanner_create(const char * _Nonnull settings);
void * _Nonnull scanner_mount(ScanSession * _Nonnull);
const char * _Nullable scanner_send(ScanSession * _Nonnull, const char * _Nonnull event);
void scanner_destroy(ScanSession * _Nonnull);
// Background I/O. The caller owns the returned UTF-8 result.
char * _Nullable scanner_save_raw(const char * _Nonnull dir, const uint8_t * _Nullable data, size_t len, bool pdf);
void scanner_free_string(char * _Nullable);

typedef struct { double x, y, w, h; } ScanRect;
ScanRect scanner_box(ScanRect, double sw, double sh, double dx, double dy, int32_t corner, double aspect);

// Optional local client bridge. Poll and dispatch on the UI thread.
typedef struct ScanAgent ScanAgent;
ScanAgent * _Nullable scanner_agent_start(void);
int32_t scanner_agent_pending(ScanAgent * _Nonnull);
char * _Nullable scanner_agent_prepare(ScanAgent * _Nonnull, const char * _Nonnull state);
void scanner_agent_finish(ScanAgent * _Nonnull);
void scanner_agent_stop(ScanAgent * _Nonnull);
char * _Nullable scanner_organize(ScanSession * _Nonnull, const char * _Nonnull input);

// Language preferences and localized strings. Release each UTF-8 copy with scanner_free_string.
char * _Nonnull scanner_language(void);
char * _Nullable scanner_translate(const char * _Nonnull key);
char * _Nonnull scanner_language_options(void);
bool scanner_set_language(const char * _Nonnull code);
