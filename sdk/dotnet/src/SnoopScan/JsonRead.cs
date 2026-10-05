using System.Collections.Generic;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace SnoopScan;

/// <summary>Lenient readers for API payloads: a missing or oddly typed field gives the default.</summary>
internal static class JsonRead
{
    public static string? String(JsonNode? node) =>
        node is JsonValue value && value.GetValueKind() == JsonValueKind.String
            ? value.GetValue<string>()
            : null;

    public static double? Number(JsonNode? node)
    {
        if (node is not JsonValue value)
        {
            return null;
        }
        switch (value.GetValueKind())
        {
            case JsonValueKind.Number:
                if (value.TryGetValue<double>(out var d))
                {
                    return d;
                }
                if (value.TryGetValue<long>(out var l))
                {
                    return l;
                }
                if (value.TryGetValue<int>(out var i))
                {
                    return i;
                }
                if (value.TryGetValue<decimal>(out var m))
                {
                    return (double)m;
                }
                return double.TryParse(value.ToJsonString(), NumberStyles.Float, CultureInfo.InvariantCulture, out var parsed)
                    ? parsed
                    : null;
            case JsonValueKind.String:
                return double.TryParse(value.GetValue<string>(), NumberStyles.Float, CultureInfo.InvariantCulture, out var s)
                    ? s
                    : null;
            default:
                return null;
        }
    }

    public static long Long(JsonNode? node) => (long)(Number(node) ?? 0);

    public static int Int(JsonNode? node) => (int)(Number(node) ?? 0);

    public static bool Bool(JsonNode? node)
    {
        if (node is not JsonValue value)
        {
            return false;
        }
        return value.GetValueKind() switch
        {
            JsonValueKind.True => true,
            JsonValueKind.Number => (Number(node) ?? 0) != 0,
            JsonValueKind.String => value.GetValue<string>().Length > 0,
            _ => false,
        };
    }

    public static IReadOnlyList<string> Strings(JsonNode? node)
    {
        var list = new List<string>();
        if (node is JsonArray array)
        {
            foreach (var item in array)
            {
                var text = String(item);
                if (text is not null)
                {
                    list.Add(text);
                }
                else if (item is not null)
                {
                    list.Add(item.ToJsonString());
                }
            }
        }
        return list;
    }

    /// <summary>The objects in an array, detached copies so callers can reuse them freely.</summary>
    public static IReadOnlyList<JsonObject> Objects(JsonNode? node)
    {
        var list = new List<JsonObject>();
        if (node is JsonArray array)
        {
            foreach (var item in array)
            {
                if (item is JsonObject obj)
                {
                    list.Add((JsonObject)obj.DeepClone());
                }
            }
        }
        return list;
    }
}
