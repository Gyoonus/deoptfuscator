"""Prototypes of standard C library functions, for calls through the PLT.

A function with external linkage named like a C11 standard library function
is that function: C11 7.1.3 reserves these names, and a program that
defines one has undefined behaviour. A call to one through the PLT passes
the arguments of its standard prototype, so the callee reads no other
argument register (liveness.py). glibc's headers call a few functions under
names reserved for the implementation (two leading underscores) in place of
the standard ones; those are listed with the prototypes glibc declares.

PROTOTYPES maps a name to the number of its integer-class arguments
(integers and pointers, in the order they take the argument registers), or
to VARIADIC. Floating-point arguments are not counted: every vector
argument register counts as read (Arch.prototype_reads). No function listed
returns a structure in memory.
"""

VARIADIC = None

PROTOTYPES = {
    # string.h
    "memcpy": 3, "memmove": 3, "memset": 3, "memcmp": 3, "memchr": 3,
    "strcpy": 2, "strncpy": 3, "strcat": 2, "strncat": 3, "strcmp": 2,
    "strncmp": 3, "strcoll": 2, "strxfrm": 3, "strchr": 2, "strrchr": 2,
    "strstr": 2, "strspn": 2, "strcspn": 2, "strpbrk": 2, "strtok": 2,
    "strlen": 1, "strerror": 1,
    # stdlib.h
    "malloc": 1, "calloc": 2, "realloc": 2, "free": 1, "aligned_alloc": 2,
    "abort": 0, "exit": 1, "atexit": 1, "getenv": 1, "system": 1,
    "atoi": 1, "atol": 1, "atoll": 1, "atof": 1, "strtod": 2, "strtof": 2,
    "strtol": 3, "strtoll": 3, "strtoul": 3, "strtoull": 3, "qsort": 4,
    "bsearch": 5, "abs": 1, "labs": 1, "llabs": 1, "rand": 0, "srand": 1,
    # ctype.h
    **dict.fromkeys(("isalnum", "isalpha", "isblank", "iscntrl", "isdigit",
                     "isgraph", "islower", "isprint", "ispunct", "isspace",
                     "isupper", "isxdigit", "tolower", "toupper"), 1),
    # stdio.h
    **dict.fromkeys(("printf", "fprintf", "sprintf", "snprintf", "scanf",
                     "fscanf", "sscanf"), VARIADIC),
    "puts": 1, "fputs": 2, "putchar": 1, "fputc": 2, "putc": 2,
    "getchar": 0, "fgetc": 1, "getc": 1, "fgets": 3, "fopen": 2,
    "fclose": 1, "fflush": 1, "fread": 4, "fwrite": 4, "fseek": 3,
    "ftell": 1, "rewind": 1, "feof": 1, "ferror": 1, "perror": 1,
    "remove": 1, "rename": 2,
    # math.h (the doubles go in vector registers)
    **dict.fromkeys(("fabs", "floor", "ceil", "sqrt", "exp", "log", "log10",
                     "sin", "cos", "tan", "asin", "acos", "atan", "round",
                     "trunc", "pow", "fmod", "atan2"), 0),
    "ldexp": 1, "frexp": 1, "modf": 1,
    # locale.h, time.h
    "localeconv": 0, "setlocale": 2, "time": 1, "clock": 0,
    # glibc: the C99 scanf functions its stdio.h calls for the standard
    # names, and what its ctype.h and errno.h macros call.
    **dict.fromkeys(("__isoc99_scanf", "__isoc99_fscanf",
                     "__isoc99_sscanf"), VARIADIC),
    "__ctype_b_loc": 0, "__ctype_tolower_loc": 0, "__ctype_toupper_loc": 0,
    "__errno_location": 0,
}


# What a standard function may do with the pointers it is given, for an
# assumption deobfuscate_so makes only when asked (libc_pointers, LIBC in
# bcf.py): that a function of PROTOTYPES keeps no pointer it is given once
# it returns, and makes no address in the caller's memory but by returning
# one it was given, except those below.
#
# KEEPS: keep a pointer they are given (strtok, for its next calls), or
# call a function they are given with pointers into an argument (qsort,
# bsearch), or register one (atexit). MAKES: store, through an argument, a
# pointer into another argument (strtol's endptr). Neither is under the
# assumption.
KEEPS = frozenset({"strtok", "qsort", "bsearch", "atexit"})
MAKES = frozenset({"strtod", "strtof", "strtol", "strtoll", "strtoul",
                   "strtoull"})
# RETURNS: return a pointer into an object an argument points to.
RETURNS = frozenset({"memcpy", "memmove", "memset", "memchr", "strcpy",
                     "strncpy", "strcat", "strncat", "strchr", "strrchr",
                     "strstr", "strpbrk", "fgets"})
# COPIES: may copy bytes from an object one argument points to into one
# another points to (a pointer stored in the first moves with them).
COPIES = frozenset({"memcpy", "memmove", "strcpy", "strncpy", "strcat",
                    "strncat", "strxfrm", "sprintf", "snprintf", "sscanf",
                    "__isoc99_sscanf"})


def plt_names(functions):
    """{PLT stub address: name} for the PLT stubs of functions listed in
    PROTOTYPES that the assumption above covers (not KEEPS or MAKES)."""
    return {a: f.name for a, f in functions.items()
            if f.is_plt and f.name in PROTOTYPES
            and f.name not in KEEPS | MAKES}


def plt_prototypes(functions):
    """{PLT stub address: PROTOTYPES entry} for the PLT stubs of functions
    listed in PROTOTYPES."""
    return {a: PROTOTYPES[f.name] for a, f in functions.items()
            if f.is_plt and f.name in PROTOTYPES}
