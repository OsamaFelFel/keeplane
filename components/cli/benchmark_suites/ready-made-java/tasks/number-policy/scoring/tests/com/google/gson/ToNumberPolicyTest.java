/*
 * Copyright (C) 2021 Google Inc.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package com.google.gson;



import static org.junit.jupiter.api.Assertions.*;
import com.google.gson.internal.LazilyParsedNumber;
import com.google.gson.stream.JsonReader;
import com.google.gson.stream.MalformedJsonException;
import java.io.IOException;
import java.io.StringReader;
import java.math.BigDecimal;
import org.junit.jupiter.api.Test;

public class ToNumberPolicyTest {
  @Test
  public void testDouble() throws IOException {
    ToNumberStrategy strategy = ToNumberPolicy.DOUBLE;
    assertEquals(10.1, strategy.readNumber(fromString("10.1")));
    assertEquals(3.141592653589793, strategy.readNumber(fromString("3.141592653589793238462643383279")));

    MalformedJsonException e =
        assertThrows(MalformedJsonException.class, () -> strategy.readNumber(fromString("1e400")));
    assertEquals("JSON forbids NaN and infinities: Infinity at line 1 column 6 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());

    JsonReader jsonReader = fromString("\"not-a-number\"");
    assertThrows(NumberFormatException.class, () -> strategy.readNumber(jsonReader));
  }

  @Test
  public void testLazilyParsedNumber() throws IOException {
    ToNumberStrategy strategy = ToNumberPolicy.LAZILY_PARSED_NUMBER;
    assertEquals(new LazilyParsedNumber("10.1"), strategy.readNumber(fromString("10.1")));
    assertEquals(new LazilyParsedNumber("3.141592653589793238462643383279"), strategy.readNumber(fromString("3.141592653589793238462643383279")));
    assertEquals(new LazilyParsedNumber("1e400"), strategy.readNumber(fromString("1e400")));
  }

  @Test
  public void testLongOrDouble() throws IOException {
    ToNumberStrategy strategy = ToNumberPolicy.LONG_OR_DOUBLE;

    Number number = strategy.readNumber(fromString("10"));
    assertEquals(10L, number);
    // Explicitly check number type because Truth compares numbers leniently
    assertInstanceOf(Long.class, number);

    number = strategy.readNumber(fromString("10.1"));
    assertEquals(10.1, number);
    assertInstanceOf(Double.class, number);

    assertEquals(3.141592653589793, strategy.readNumber(fromString("3.141592653589793238462643383279")));
    assertEquals(1e23, strategy.readNumber(fromString("1e23")));

    assertEquals(10L, strategy.readNumber(fromString("\"10\"")));
    // Number as string which is not a valid JSON number but which is accepted by `Long#parseLong`
    assertEquals(10L, strategy.readNumber(fromString("\"+10\"")));

    Exception e =
        assertThrows(MalformedJsonException.class, () -> strategy.readNumber(fromString("1e400")));
    assertEquals("JSON forbids NaN and infinities: Infinity; at path $", e.getMessage());

    e =
        assertThrows(
            JsonParseException.class, () -> strategy.readNumber(fromString("\"not-a-number\"")));
    assertEquals("Cannot parse not-a-number; at path $", e.getMessage());

    assertEquals(Double.NaN, strategy.readNumber(fromStringLenient("NaN")));
    assertEquals(Double.POSITIVE_INFINITY, strategy.readNumber(fromStringLenient("Infinity")));
    assertEquals(Double.NEGATIVE_INFINITY, strategy.readNumber(fromStringLenient("-Infinity")));

    e = assertThrows(MalformedJsonException.class, () -> strategy.readNumber(fromString("NaN")));
    assertEquals("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON at line 1"
                + " column 1 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());

    e =
        assertThrows(
            MalformedJsonException.class, () -> strategy.readNumber(fromString("Infinity")));
    assertEquals("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON at line 1"
                + " column 1 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());

    e =
        assertThrows(
            MalformedJsonException.class, () -> strategy.readNumber(fromString("-Infinity")));
    assertEquals("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON at line 1"
                + " column 1 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testBigDecimal() throws IOException {
    ToNumberStrategy strategy = ToNumberPolicy.BIG_DECIMAL;
    assertEquals(new BigDecimal("10.1"), strategy.readNumber(fromString("10.1")));
    assertEquals(new BigDecimal("3.141592653589793238462643383279"), strategy.readNumber(fromString("3.141592653589793238462643383279")));
    assertEquals(new BigDecimal("1e400"), strategy.readNumber(fromString("1e400")));

    JsonReader jsonReader = fromString("\"not-a-number\"");
    JsonParseException e =
        assertThrows(JsonParseException.class, () -> strategy.readNumber(jsonReader));
    assertEquals("Cannot parse not-a-number; at path $", e.getMessage());
  }

  @Test
  public void testNullsAreNeverExpected() {
    JsonReader jsonReader = fromString("null");
    IllegalStateException e =
        assertThrows(
            IllegalStateException.class, () -> ToNumberPolicy.DOUBLE.readNumber(jsonReader));
    assertEquals("Expected a double but was NULL at line 1 column 5 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#adapter-not-null-safe", e.getMessage());

    e =
        assertThrows(
            IllegalStateException.class,
            () -> ToNumberPolicy.LAZILY_PARSED_NUMBER.readNumber(fromString("null")));
    assertEquals("Expected a string but was NULL at line 1 column 5 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#adapter-not-null-safe", e.getMessage());

    e =
        assertThrows(
            IllegalStateException.class,
            () -> ToNumberPolicy.LONG_OR_DOUBLE.readNumber(fromString("null")));
    assertEquals("Expected a string but was NULL at line 1 column 5 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#adapter-not-null-safe", e.getMessage());

    e =
        assertThrows(
            IllegalStateException.class,
            () -> ToNumberPolicy.BIG_DECIMAL.readNumber(fromString("null")));
    assertEquals("Expected a string but was NULL at line 1 column 5 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#adapter-not-null-safe", e.getMessage());
  }

  private static JsonReader fromString(String json) {
    return new JsonReader(new StringReader(json));
  }

  private static JsonReader fromStringLenient(String json) {
    JsonReader jsonReader = fromString(json);
    jsonReader.setStrictness(Strictness.LENIENT);
    return jsonReader;
  }
}
