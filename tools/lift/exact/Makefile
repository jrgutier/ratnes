CC ?= cc
# gnu11, not c11: bfs.c uses clock_gettime, which strict C11 hides on glibc.
CFLAGS ?= -O3 -Wall -Wextra -std=gnu11
LDFLAGS ?= -lz -pthread
OUT ?= .

LIB_OBJS = $(OUT)/lift.o $(OUT)/pad.o $(OUT)/instr.o $(OUT)/bfs.o $(OUT)/gpu.o
BIN = $(OUT)/lift-exact
LIB = $(OUT)/liblift.a

ifeq ($(shell uname -s),Linux)
LDLIBS += -ldl
endif

.PHONY: all clean

all: $(LIB) $(BIN)

$(OUT)/%.o: %.c lift.h pad.h instr.h bfs.h gpu.h
	@mkdir -p $(OUT)
	$(CC) $(CFLAGS) -I$(OUT) -c -o $@ $<

# Embed the shared interpreter and kernels. No SDK or source tree is needed
# at run time. Only the driver compiles the OpenCL C code, on first use.
.INTERMEDIATE: $(OUT)/search.inc
$(OUT)/gpu.o: $(OUT)/search.inc
$(OUT)/search.inc: search.cl lift.c lift.h
	@mkdir -p $(OUT)
	$(CC) -E -P -x c -DLIFT_OPENCL $< -o $@.tmp
	sed 's/\\/\\\\/g; s/"/\\"/g; s/^/"/; s/$$/\\n"/' $@.tmp > $@
	rm -f $@.tmp

$(LIB): $(LIB_OBJS)
	@mkdir -p $(OUT)
	$(AR) rcs $@ $(LIB_OBJS)

$(BIN): $(OUT)/main.o $(LIB)
	@mkdir -p $(OUT)
	$(CC) $(CFLAGS) -o $@ $(OUT)/main.o $(LIB) $(LDFLAGS) $(LDLIBS)

clean:
	rm -f $(OUT)/*.o $(OUT)/search.inc $(OUT)/search.inc.tmp $(LIB) $(BIN)
