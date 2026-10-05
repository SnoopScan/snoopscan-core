package com.snoopscan;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.ToNumberPolicy;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** JSON plumbing and lenient readers for the generic maps Gson produces. */
final class Json {

    /** Integers stay {@code Long} in generic maps rather than becoming {@code Double}. */
    static final Gson GSON = new GsonBuilder()
            .setObjectToNumberStrategy(ToNumberPolicy.LONG_OR_DOUBLE)
            .disableHtmlEscaping()
            .create();

    private Json() {}

    static String write(Object value) {
        return GSON.toJson(value);
    }

    /** Parses any JSON value; throws on anything that is not JSON. */
    static Object read(String text) {
        return GSON.fromJson(text, Object.class);
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> map(Object value) {
        if (value instanceof Map) {
            return (Map<String, Object>) value;
        }
        return Collections.emptyMap();
    }

    static Map<String, Object> mapOrNull(Object value) {
        return value instanceof Map ? map(value) : null;
    }

    @SuppressWarnings("unchecked")
    static List<Object> list(Object value) {
        if (value instanceof List) {
            return (List<Object>) value;
        }
        return Collections.emptyList();
    }

    static List<Map<String, Object>> listOfMaps(Object value) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (Object item : list(value)) {
            if (item instanceof Map) {
                out.add(map(item));
            }
        }
        return out;
    }

    static List<String> strings(Object value) {
        List<String> out = new ArrayList<>();
        for (Object item : list(value)) {
            if (item != null) {
                out.add(String.valueOf(item));
            }
        }
        return out;
    }

    static String string(Object value) {
        return value == null ? null : String.valueOf(value);
    }

    static long number(Object value) {
        if (value instanceof Number) {
            return ((Number) value).longValue();
        }
        if (value instanceof String) {
            try {
                return (long) Double.parseDouble((String) value);
            } catch (NumberFormatException ignored) {
                return 0;
            }
        }
        return 0;
    }

    static double decimal(Object value) {
        if (value instanceof Number) {
            return ((Number) value).doubleValue();
        }
        if (value instanceof String) {
            try {
                return Double.parseDouble((String) value);
            } catch (NumberFormatException ignored) {
                return 0;
            }
        }
        return 0;
    }

    static boolean bool(Object value) {
        if (value instanceof Boolean) {
            return (Boolean) value;
        }
        return value != null && !Boolean.FALSE.equals(value) && !"".equals(value)
                && !(value instanceof Number && ((Number) value).doubleValue() == 0);
    }

    /** A shallow copy, so a caller's options map is never mutated. */
    static Map<String, Object> body(Map<String, Object> options) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (options != null) {
            out.putAll(options);
        }
        return out;
    }

    /** {@code {key: value, ...options}}: the named argument first, then the options as given. */
    static Map<String, Object> body(String key, Object value, Map<String, Object> options) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put(key, value);
        if (options != null) {
            out.putAll(options);
        }
        return out;
    }
}
