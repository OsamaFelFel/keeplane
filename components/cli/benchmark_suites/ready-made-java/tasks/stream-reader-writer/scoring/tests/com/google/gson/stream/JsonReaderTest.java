/*
 * Copyright (C) 2010 Google Inc.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package com.google.gson.stream;

import static org.junit.jupiter.api.Assertions.*;
import static com.google.gson.stream.JsonToken.BEGIN_ARRAY;
import static com.google.gson.stream.JsonToken.BEGIN_OBJECT;
import static com.google.gson.stream.JsonToken.BOOLEAN;
import static com.google.gson.stream.JsonToken.END_ARRAY;
import static com.google.gson.stream.JsonToken.NAME;
import static com.google.gson.stream.JsonToken.NULL;
import static com.google.gson.stream.JsonToken.NUMBER;
import static com.google.gson.stream.JsonToken.STRING;


import com.google.gson.Strictness;
import java.io.EOFException;
import java.io.IOException;
import java.io.Reader;
import java.io.StringReader;
import java.util.Arrays;
import java.util.List;
import org.junit.jupiter.api.Test;

@SuppressWarnings("resource")
public final class JsonReaderTest {

  @Test
  public void testDefaultStrictness() {
    JsonReader reader = new JsonReader(reader("{}"));
    assertEquals(Strictness.LEGACY_STRICT, reader.getStrictness());
  }

  @SuppressWarnings("deprecation") // for JsonReader.setLenient
  @Test
  public void testSetLenientTrue() {
    JsonReader reader = new JsonReader(reader("{}"));
    reader.setLenient(true);
    assertEquals(Strictness.LENIENT, reader.getStrictness());
  }

  @SuppressWarnings("deprecation") // for JsonReader.setLenient
  @Test
  public void testSetLenientFalse() {
    JsonReader reader = new JsonReader(reader("{}"));
    reader.setLenient(false);
    assertEquals(Strictness.LEGACY_STRICT, reader.getStrictness());
  }

  @Test
  public void testSetStrictness() {
    JsonReader reader = new JsonReader(reader("{}"));
    reader.setStrictness(Strictness.STRICT);
    assertEquals(Strictness.STRICT, reader.getStrictness());
  }

  @Test
  public void testSetStrictnessNull() {
    JsonReader reader = new JsonReader(reader("{}"));
    assertThrows(NullPointerException.class, () -> reader.setStrictness(null));
  }

  @Test
  public void testEscapedNewlineNotAllowedInStrictMode() {
    String json = "\"\\\n\"";
    JsonReader reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.STRICT);

    IOException expected = assertThrows(IOException.class, reader::nextString);
    assertTrue(expected.getMessage().startsWith("Cannot escape a newline character in strict mode"));
  }

  @Test
  public void testEscapedNewlineAllowedInDefaultMode() throws IOException {
    String json = "\"\\\n\"";
    JsonReader reader = new JsonReader(reader(json));
    assertEquals("\n", reader.nextString());
  }

  @Test
  public void testStrictModeFailsToParseUnescapedControlCharacter() {
    String json = "\"\0\"";
    JsonReader reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.STRICT);

    IOException expected = assertThrows(IOException.class, reader::nextString);
    assertTrue(expected.getMessage().startsWith("Unescaped control characters (\\u0000-\\u001F) are not allowed in strict mode"));

    json = "\"\t\"";
    reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.STRICT);

    expected = assertThrows(IOException.class, reader::nextString);
    assertTrue(expected.getMessage().startsWith("Unescaped control characters (\\u0000-\\u001F) are not allowed in strict mode"));

    json = "\"\u001F\"";
    reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.STRICT);

    expected = assertThrows(IOException.class, reader::nextString);
    assertTrue(expected.getMessage().startsWith("Unescaped control characters (\\u0000-\\u001F) are not allowed in strict mode"));
  }

  @Test
  public void testStrictModeAllowsOtherControlCharacters() throws IOException {
    // JSON specification only forbids control characters U+0000 - U+001F, other control characters
    // should be allowed
    String json = "\"\u007F\u009F\"";
    JsonReader reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.STRICT);
    assertEquals("\u007F\u009F", reader.nextString());
  }

  private static final String[][] UNPAIRED_SURROGATES = {
    {"\\uD800", "Expected Unicode escape for low surrogate char "},
    {"\\uDC00", "Unpaired low surrogate char "},
    {"\uD800", "Expected low surrogate char "},
    {"\uDC00", "Unpaired low surrogate char "},
  };

  @Test
  public void testStrictModeRejectsUnpairedSurrogates() throws IOException {
    for (String[] unpaired : UNPAIRED_SURROGATES) {
      String json = '"' + unpaired[0] + '"';

      JsonReader reader = new JsonReader(reader(json));
      reader.setStrictness(Strictness.STRICT);
      IOException expected = assertThrows(IOException.class, reader::nextString);
      assertTrue(expected.getMessage().startsWith(unpaired[1]));

      JsonReader readerName = new JsonReader(reader("{" + json + ":1}"));
      readerName.setStrictness(Strictness.STRICT);
      readerName.beginObject();
      expected = assertThrows(IOException.class, readerName::nextName);
      assertTrue(expected.getMessage().startsWith(unpaired[1]));
    }
  }

  @Test
  public void testStrictModeAllowsPairedSurrogates() throws IOException {
    for (String stringContent : new String[] {"\uD834\uDD1E", "\\uD834\\uDD1E"}) {
      JsonReader reader = new JsonReader(reader('"' + stringContent + '"'));
      reader.setStrictness(Strictness.STRICT);
      assertEquals("\uD834\uDD1E", reader.nextString());
    }
  }

  @Test
  public void testNonStrictModeParsesUnescapedControlCharacter() throws IOException {
    String json = "\"\t\"";
    JsonReader reader = new JsonReader(reader(json));
    assertEquals("\t", reader.nextString());
  }

  @Test
  public void testCapitalizedTrueFailWhenStrict() {
    JsonReader reader = new JsonReader(reader("TRUE"));
    reader.setStrictness(Strictness.STRICT);

    IOException expected = assertThrows(IOException.class, reader::nextBoolean);
    assertTrue(expected.getMessage().startsWith("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON"
                + " at line 1 column 1 path $\n"));

    reader = new JsonReader(reader("True"));
    reader.setStrictness(Strictness.STRICT);

    expected = assertThrows(IOException.class, reader::nextBoolean);
    assertTrue(expected.getMessage().startsWith("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON"
                + " at line 1 column 1 path $\n"));
  }

  @Test
  public void testCapitalizedFalseFailWhenStrict() {
    JsonReader reader = new JsonReader(reader("FALSE"));
    reader.setStrictness(Strictness.STRICT);

    IOException expected = assertThrows(IOException.class, reader::nextBoolean);
    assertTrue(expected.getMessage().startsWith("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON"
                + " at line 1 column 1 path $\n"));

    reader = new JsonReader(reader("FaLse"));
    reader.setStrictness(Strictness.STRICT);

    expected = assertThrows(IOException.class, reader::nextBoolean);
    assertTrue(expected.getMessage().startsWith("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON"
                + " at line 1 column 1 path $\n"));
  }

  @Test
  public void testCapitalizedNullFailWhenStrict() {
    JsonReader reader = new JsonReader(reader("NULL"));
    reader.setStrictness(Strictness.STRICT);

    IOException expected = assertThrows(IOException.class, reader::nextNull);
    assertTrue(expected.getMessage().startsWith("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON"
                + " at line 1 column 1 path $\n"));

    reader = new JsonReader(reader("nulL"));
    reader.setStrictness(Strictness.STRICT);

    expected = assertThrows(IOException.class, reader::nextNull);
    assertTrue(expected.getMessage().startsWith("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON"
                + " at line 1 column 1 path $\n"));
  }

  @Test
  public void testReadArray() throws IOException {
    JsonReader reader = new JsonReader(reader("[true, true]"));
    reader.beginArray();
    assertTrue(reader.nextBoolean());
    assertTrue(reader.nextBoolean());
    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testReadEmptyArray() throws IOException {
    JsonReader reader = new JsonReader(reader("[]"));
    reader.beginArray();
    assertFalse(reader.hasNext());
    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testReadObject() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\": \"android\", \"b\": \"banana\"}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertEquals("android", reader.nextString());
    assertEquals("b", reader.nextName());
    assertEquals("banana", reader.nextString());
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testReadEmptyObject() throws IOException {
    JsonReader reader = new JsonReader(reader("{}"));
    reader.beginObject();
    assertFalse(reader.hasNext());
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testHasNextEndOfDocument() throws IOException {
    JsonReader reader = new JsonReader(reader("{}"));
    reader.beginObject();
    reader.endObject();
    assertFalse(reader.hasNext());
  }

  @Test
  public void testSkipArray() throws IOException {
    JsonReader reader =
        new JsonReader(reader("{\"a\": [\"one\", \"two\", \"three\"], \"b\": 123}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    reader.skipValue();
    assertEquals("b", reader.nextName());
    assertEquals(123, reader.nextInt());
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testSkipArrayAfterPeek() throws Exception {
    JsonReader reader =
        new JsonReader(reader("{\"a\": [\"one\", \"two\", \"three\"], \"b\": 123}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertEquals(BEGIN_ARRAY, reader.peek());
    reader.skipValue();
    assertEquals("b", reader.nextName());
    assertEquals(123, reader.nextInt());
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testSkipTopLevelObject() throws Exception {
    JsonReader reader =
        new JsonReader(reader("{\"a\": [\"one\", \"two\", \"three\"], \"b\": 123}"));
    reader.skipValue();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testSkipObject() throws IOException {
    JsonReader reader =
        new JsonReader(
            reader("{\"a\": { \"c\": [], \"d\": [true, true, {}] }, \"b\": \"banana\"}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    reader.skipValue();
    assertEquals("b", reader.nextName());
    reader.skipValue();
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testSkipObjectAfterPeek() throws Exception {
    String json =
        "{"
            + "  \"one\": { \"num\": 1 }"
            + ", \"two\": { \"num\": 2 }"
            + ", \"three\": { \"num\": 3 }"
            + "}";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginObject();
    assertEquals("one", reader.nextName());
    assertEquals(BEGIN_OBJECT, reader.peek());
    reader.skipValue();
    assertEquals("two", reader.nextName());
    assertEquals(BEGIN_OBJECT, reader.peek());
    reader.skipValue();
    assertEquals("three", reader.nextName());
    reader.skipValue();
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testSkipObjectName() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\": 1}"));
    reader.beginObject();
    reader.skipValue();
    assertEquals(JsonToken.NUMBER, reader.peek());
    assertEquals("$.<skipped>", reader.getPath());
    assertEquals(1, reader.nextInt());
  }

  @Test
  public void testSkipObjectNameSingleQuoted() throws IOException {
    JsonReader reader = new JsonReader(reader("{'a': 1}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    reader.skipValue();
    assertEquals(JsonToken.NUMBER, reader.peek());
    assertEquals("$.<skipped>", reader.getPath());
    assertEquals(1, reader.nextInt());
  }

  @Test
  public void testSkipObjectNameUnquoted() throws IOException {
    JsonReader reader = new JsonReader(reader("{a: 1}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    reader.skipValue();
    assertEquals(JsonToken.NUMBER, reader.peek());
    assertEquals("$.<skipped>", reader.getPath());
    assertEquals(1, reader.nextInt());
  }

  @Test
  public void testSkipInteger() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":123456789,\"b\":-123456789}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    reader.skipValue();
    assertEquals("b", reader.nextName());
    reader.skipValue();
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testSkipDouble() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":-123.456e-789,\"b\":123456789.0}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    reader.skipValue();
    assertEquals("b", reader.nextName());
    reader.skipValue();
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testSkipValueAfterEndOfDocument() throws IOException {
    JsonReader reader = new JsonReader(reader("{}"));
    reader.beginObject();
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());

    assertEquals("$", reader.getPath());
    reader.skipValue();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
    assertEquals("$", reader.getPath());
  }

  @Test
  public void testSkipValueAtArrayEnd() throws IOException {
    JsonReader reader = new JsonReader(reader("[]"));
    reader.beginArray();
    reader.skipValue();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
    assertEquals("$", reader.getPath());
  }

  @Test
  public void testSkipValueAtObjectEnd() throws IOException {
    JsonReader reader = new JsonReader(reader("{}"));
    reader.beginObject();
    reader.skipValue();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
    assertEquals("$", reader.getPath());
  }

  @Test
  public void testHelloWorld() throws IOException {
    String json =
        "{\n" //
            + "   \"hello\": true,\n" //
            + "   \"foo\": [\"world\"]\n" //
            + "}";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginObject();
    assertEquals("hello", reader.nextName());
    assertTrue(reader.nextBoolean());
    assertEquals("foo", reader.nextName());
    reader.beginArray();
    assertEquals("world", reader.nextString());
    reader.endArray();
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testInvalidJsonInput() throws IOException {
    String json =
        "{\n" //
            + "   \"h\\ello\": true,\n" //
            + "   \"foo\": [\"world\"]\n" //
            + "}";

    JsonReader reader = new JsonReader(reader(json));
    reader.beginObject();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextName());
    assertEquals("Invalid escape sequence at line 2 column 8 path $.\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @SuppressWarnings("unused")
  @Test
  public void testNulls() {
    assertThrows(NullPointerException.class, () -> new JsonReader(null));
  }

  @Test
  public void testEmptyString() {
    assertThrows(EOFException.class, () -> new JsonReader(reader("")).beginArray());
    assertThrows(EOFException.class, () -> new JsonReader(reader("")).beginObject());
  }

  @Test
  public void testCharacterUnescaping() throws IOException {
    String json =
        "[\"a\","
            + "\"a\\\"\","
            + "\"\\\"\","
            + "\":\","
            + "\",\","
            + "\"\\b\","
            + "\"\\f\","
            + "\"\\n\","
            + "\"\\r\","
            + "\"\\t\","
            + "\" \","
            + "\"\\\\\","
            + "\"{\","
            + "\"}\","
            + "\"[\","
            + "\"]\","
            + "\"\\u0000\","
            + "\"\\u0019\","
            + "\"\\u20AC\""
            + "]";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    assertEquals("a", reader.nextString());
    assertEquals("a\"", reader.nextString());
    assertEquals("\"", reader.nextString());
    assertEquals(":", reader.nextString());
    assertEquals(",", reader.nextString());
    assertEquals("\b", reader.nextString());
    assertEquals("\f", reader.nextString());
    assertEquals("\n", reader.nextString());
    assertEquals("\r", reader.nextString());
    assertEquals("\t", reader.nextString());
    assertEquals(" ", reader.nextString());
    assertEquals("\\", reader.nextString());
    assertEquals("{", reader.nextString());
    assertEquals("}", reader.nextString());
    assertEquals("[", reader.nextString());
    assertEquals("]", reader.nextString());
    assertEquals("\0", reader.nextString());
    assertEquals("\u0019", reader.nextString());
    assertEquals("\u20AC", reader.nextString());
    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testReaderDoesNotTreatU2028U2029AsNewline() throws IOException {
    // This test shows that the JSON string [\n"whatever"] is seen as valid
    // And the JSON string [\u2028"whatever"] is not.
    String jsonInvalid2028 = "[\u2028\"whatever\"]";
    JsonReader readerInvalid2028 = new JsonReader(reader(jsonInvalid2028));
    readerInvalid2028.beginArray();
    assertThrows(IOException.class, readerInvalid2028::nextString);

    String jsonInvalid2029 = "[\u2029\"whatever\"]";
    JsonReader readerInvalid2029 = new JsonReader(reader(jsonInvalid2029));
    readerInvalid2029.beginArray();
    assertThrows(IOException.class, readerInvalid2029::nextString);

    String jsonValid = "[\n\"whatever\"]";
    JsonReader readerValid = new JsonReader(reader(jsonValid));
    readerValid.beginArray();
    assertEquals("whatever", readerValid.nextString());

    // And even in STRICT mode U+2028 and U+2029 are not considered control characters
    // and can appear unescaped in JSON string
    String jsonValid2028And2029 = "\"whatever\u2028\u2029\"";
    JsonReader readerValid2028And2029 = new JsonReader(reader(jsonValid2028And2029));
    readerValid2028And2029.setStrictness(Strictness.STRICT);
    assertEquals("whatever\u2028\u2029", readerValid2028And2029.nextString());
  }

  @Test
  public void testEscapeCharacterQuoteInStrictMode() {
    String json = "\"\\'\"";
    JsonReader reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.STRICT);

    IOException expected = assertThrows(IOException.class, reader::nextString);
    assertTrue(expected.getMessage().startsWith("Invalid escaped character \"'\" in strict mode"));
  }

  @Test
  public void testEscapeCharacterQuoteWithoutStrictMode() throws IOException {
    String json = "\"\\'\"";
    JsonReader reader = new JsonReader(reader(json));
    assertEquals("'", reader.nextString());
  }

  @Test
  public void testUnescapingInvalidCharacters() throws IOException {
    String json = "[\"\\u000g\"]";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextString());
    assertEquals("Malformed Unicode escape \\u000g at line 1 column 5 path $[0]\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testUnescapingTruncatedCharacters() throws IOException {
    String json = "[\"\\u000";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextString());
    assertEquals("Unterminated escape sequence at line 1 column 5 path $[0]\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testUnescapingTruncatedSequence() throws IOException {
    String json = "[\"\\";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextString());
    assertEquals("Unterminated escape sequence at line 1 column 4 path $[0]\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testIntegersWithFractionalPartSpecified() throws IOException {
    JsonReader reader = new JsonReader(reader("[1.0,1.0,1.0]"));
    reader.beginArray();
    assertEquals(1.0, reader.nextDouble());
    assertEquals(1, reader.nextInt());
    assertEquals(1L, reader.nextLong());
  }

  @Test
  public void testDoubles() throws IOException {
    String json =
        "[-0.0,"
            + "1.0,"
            + "1.7976931348623157E308,"
            + "4.9E-324,"
            + "0.0,"
            + "0.00,"
            + "-0.5,"
            + "2.2250738585072014E-308,"
            + "3.141592653589793,"
            + "2.718281828459045,"
            + "0,"
            + "0.01,"
            + "0e0,"
            + "1e+0,"
            + "1e-0,"
            + "1e0000," // leading 0 is allowed for exponent
            + "1e00001,"
            + "1e+1]";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    assertEquals(-0.0, reader.nextDouble());
    assertEquals(1.0, reader.nextDouble());
    assertEquals(1.7976931348623157E308, reader.nextDouble());
    assertEquals(4.9E-324, reader.nextDouble());
    assertEquals(0.0, reader.nextDouble());
    assertEquals(0.0, reader.nextDouble());
    assertEquals(-0.5, reader.nextDouble());
    assertEquals(2.2250738585072014E-308, reader.nextDouble());
    assertEquals(3.141592653589793, reader.nextDouble());
    assertEquals(2.718281828459045, reader.nextDouble());
    assertEquals(0.0, reader.nextDouble());
    assertEquals(0.01, reader.nextDouble());
    assertEquals(0.0, reader.nextDouble());
    assertEquals(1.0, reader.nextDouble());
    assertEquals(1.0, reader.nextDouble());
    assertEquals(1.0, reader.nextDouble());
    assertEquals(10.0, reader.nextDouble());
    assertEquals(10.0, reader.nextDouble());
    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testStrictNonFiniteDoubles() throws IOException {
    String json = "[NaN]";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextDouble());
    assertStrictError(e, "line 1 column 2 path $[0]");
  }

  @Test
  public void testStrictQuotedNonFiniteDoubles() throws IOException {
    String json = "[\"NaN\"]";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextDouble());
    assertEquals("JSON forbids NaN and infinities: NaN at line 1 column 7 path $[0]\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testLenientNonFiniteDoubles() throws IOException {
    String json = "[NaN, -Infinity, Infinity]";
    JsonReader reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertTrue(Double.isNaN(reader.nextDouble()));
    assertEquals(Double.NEGATIVE_INFINITY, reader.nextDouble());
    assertEquals(Double.POSITIVE_INFINITY, reader.nextDouble());
    reader.endArray();
  }

  @Test
  public void testLenientQuotedNonFiniteDoubles() throws IOException {
    String json = "[\"NaN\", \"-Infinity\", \"Infinity\"]";
    JsonReader reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertTrue(Double.isNaN(reader.nextDouble()));
    assertEquals(Double.NEGATIVE_INFINITY, reader.nextDouble());
    assertEquals(Double.POSITIVE_INFINITY, reader.nextDouble());
    reader.endArray();
  }

  /** Regression test for https://github.com/google/gson/issues/1564 */
  @Test
  public void testNextDoubleNumberFormatExceptionContainsLocation() throws IOException {
    JsonReader reader = new JsonReader(reader("[\"\" ]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    NumberFormatException e = assertThrows(NumberFormatException.class, () -> reader.nextDouble());
    assertTrue(e.getMessage().contains("path $[0]"));
  }

  /** Regression test for https://github.com/google/gson/issues/1564 */
  @Test
  public void testNextIntNumberFormatExceptionContainsLocation() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"x\": \"\"}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    var unused = reader.nextName();
    NumberFormatException e = assertThrows(NumberFormatException.class, () -> reader.nextInt());
    assertTrue(e.getMessage().contains("path $.x"));
  }

  /** Regression test for https://github.com/google/gson/issues/1564 */
  @Test
  public void testNextLongNumberFormatExceptionContainsLocation() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"y\": \"\"}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    var unused = reader.nextName();
    NumberFormatException e = assertThrows(NumberFormatException.class, () -> reader.nextLong());
    assertTrue(e.getMessage().contains("path $.y"));
  }

  @Test
  public void testStrictNonFiniteDoublesWithSkipValue() throws IOException {
    String json = "[NaN]";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 2 path $[0]");
  }

  @Test
  public void testLongs() throws IOException {
    String json =
        "[0,0,0," + "1,1,1," + "-1,-1,-1," + "-9223372036854775808," + "9223372036854775807]";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    assertEquals(0L, reader.nextLong());
    assertEquals(0, reader.nextInt());
    assertEquals(0.0, reader.nextDouble());
    assertEquals(1L, reader.nextLong());
    assertEquals(1, reader.nextInt());
    assertEquals(1.0, reader.nextDouble());
    assertEquals(-1L, reader.nextLong());
    assertEquals(-1, reader.nextInt());
    assertEquals(-1.0, reader.nextDouble());

    assertThrows(NumberFormatException.class, () -> reader.nextInt());
    assertEquals(Long.MIN_VALUE, reader.nextLong());

    assertThrows(NumberFormatException.class, () -> reader.nextInt());
    assertEquals(Long.MAX_VALUE, reader.nextLong());

    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testNonAsciiDigits() throws IOException {
    String asciiDigits = "123";
    String nonAsciiDigits = "１２３"; // full-width digits

    // These should work
    assertEquals(123, new JsonReader(reader(asciiDigits)).nextInt());
    assertEquals(123L, new JsonReader(reader(asciiDigits)).nextLong());
    assertEquals(123, new JsonReader(reader('"' + asciiDigits + '"')).nextInt());
    assertEquals(123L, new JsonReader(reader('"' + asciiDigits + '"')).nextLong());

    // Integer.parseInt happily accepts non-ASCII digits...
    assertEquals(123, Integer.parseInt(nonAsciiDigits));

    // ...but nevertheless these should not work
    assertThrows(
        MalformedJsonException.class, () -> new JsonReader(reader(nonAsciiDigits)).nextInt());
    assertThrows(
        MalformedJsonException.class, () -> new JsonReader(reader(nonAsciiDigits)).nextLong());
    assertThrows(
        MalformedJsonException.class,
        () -> new JsonReader(reader('"' + nonAsciiDigits + '"')).nextInt());
    assertThrows(
        MalformedJsonException.class,
        () -> new JsonReader(reader('"' + nonAsciiDigits + '"')).nextLong());
  }

  @Test
  public void testNumberWithOctalPrefix() throws IOException {
    String number = "01";
    String expectedLocation = "line 1 column 1 path $";

    var e = assertThrows(MalformedJsonException.class, () -> new JsonReader(reader(number)).peek());
    assertStrictError(e, expectedLocation);

    e = assertThrows(MalformedJsonException.class, () -> new JsonReader(reader(number)).nextInt());
    assertStrictError(e, expectedLocation);

    e = assertThrows(MalformedJsonException.class, () -> new JsonReader(reader(number)).nextLong());
    assertStrictError(e, expectedLocation);

    e =
        assertThrows(
            MalformedJsonException.class, () -> new JsonReader(reader(number)).nextDouble());
    assertStrictError(e, expectedLocation);

    e =
        assertThrows(
            MalformedJsonException.class, () -> new JsonReader(reader(number)).nextString());
    assertStrictError(e, expectedLocation);
  }

  /**
   * Regression test for a bug where {@code peekNumber} rejected a valid numeric literal whose
   * prefix happened to be a multiple of 2<sup>64</sup>. The {@code long} accumulator wraps to
   * exactly zero in that case, which the old "leading zero" guard misread as an octal prefix.
   */
  @Test
  public void testNumberLongAccumulatorOverflowsToZero() throws IOException {
    String number = "184467440737095516160";
    JsonReader reader = new JsonReader(reader(number));
    reader.setStrictness(Strictness.STRICT);
    assertEquals(NUMBER, reader.peek());
    assertEquals(number, reader.nextString());
  }

  @Test
  public void testBooleans() throws IOException {
    JsonReader reader = new JsonReader(reader("[true,false]"));
    reader.beginArray();
    assertTrue(reader.nextBoolean());
    assertFalse(reader.nextBoolean());
    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testPeekingUnquotedStringsPrefixedWithBooleans() throws IOException {
    JsonReader reader = new JsonReader(reader("[truey]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(STRING, reader.peek());

    var e = assertThrows(IllegalStateException.class, () -> reader.nextBoolean());
    assertUnexpectedStructureError(e, "a boolean", "STRING", "line 1 column 2 path $[0]");

    assertEquals("truey", reader.nextString());
    reader.endArray();
  }

  @Test
  public void testMalformedNumbers() throws IOException {
    assertNotANumber("-");
    assertNotANumber(".");

    // plus sign is not allowed for integer part
    assertNotANumber("+1");

    // leading 0 is not allowed for integer part
    assertNotANumber("00");
    assertNotANumber("01");

    // exponent lacks digit
    assertNotANumber("e");
    assertNotANumber("0e");
    assertNotANumber(".e");
    assertNotANumber("0.e");
    assertNotANumber("-.0e");

    // no integer
    assertNotANumber("e1");
    assertNotANumber(".e1");
    assertNotANumber("-e1");

    // trailing characters
    assertNotANumber("1x");
    assertNotANumber("1.1x");
    assertNotANumber("1e1x");
    assertNotANumber("1ex");
    assertNotANumber("1.1ex");
    assertNotANumber("1.1e1x");

    // fraction has no digit
    assertNotANumber("0.");
    assertNotANumber("-0.");
    assertNotANumber("0.e1");
    assertNotANumber("-0.e1");

    // no leading digit
    assertNotANumber(".0");
    assertNotANumber("-.0");
    assertNotANumber(".0e1");
    assertNotANumber("-.0e1");

    // non-ASCII digits (these are full-width digits)
    assertNotANumber("１２.３");
  }

  private static void assertNotANumber(String s) throws IOException {
    JsonReader reader = new JsonReader(reader(s));
    reader.setStrictness(Strictness.LENIENT);
    assertEquals(JsonToken.STRING, reader.peek());
    assertEquals(s, reader.nextString());

    JsonReader strictReader = new JsonReader(reader(s));
    var e =
        assertThrows(
            MalformedJsonException.class,
            () -> strictReader.nextDouble(),
            "Should have failed reading " + s + " as double");
    assertTrue(e.getMessage().startsWith("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON"));
  }

  @Test
  public void testPeekingUnquotedStringsPrefixedWithIntegers() throws IOException {
    JsonReader reader = new JsonReader(reader("[12.34e5x]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(STRING, reader.peek());

    assertThrows(NumberFormatException.class, () -> reader.nextInt());
    assertEquals("12.34e5x", reader.nextString());
  }

  @Test
  public void testPeekLongMinValue() throws IOException {
    JsonReader reader = new JsonReader(reader("[-9223372036854775808]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(NUMBER, reader.peek());
    assertEquals(-9223372036854775808L, reader.nextLong());
  }

  @Test
  public void testPeekLongMaxValue() throws IOException {
    JsonReader reader = new JsonReader(reader("[9223372036854775807]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(NUMBER, reader.peek());
    assertEquals(9223372036854775807L, reader.nextLong());
  }

  @Test
  public void testLongLargerThanMaxLongThatWrapsAround() throws IOException {
    JsonReader reader = new JsonReader(reader("[22233720368547758070]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(NUMBER, reader.peek());
    assertThrows(NumberFormatException.class, () -> reader.nextLong());
  }

  @Test
  public void testLongLargerThanMinLongThatWrapsAround() throws IOException {
    JsonReader reader = new JsonReader(reader("[-22233720368547758070]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(NUMBER, reader.peek());
    assertThrows(NumberFormatException.class, () -> reader.nextLong());
  }

  /** Issue 1053, negative zero. */
  @Test
  public void testNegativeZero() throws Exception {
    JsonReader reader = new JsonReader(reader("[-0]"));
    reader.setStrictness(Strictness.LEGACY_STRICT);
    reader.beginArray();
    assertEquals(NUMBER, reader.peek());
    assertEquals("-0", reader.nextString());
  }

  @Test
  public void testPeekMuchLargerThanLongMinValue() throws IOException {
    @SuppressWarnings("FloatingPointLiteralPrecision")
    double d = -92233720368547758080d;
    JsonReader reader = new JsonReader(reader("[-92233720368547758080]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(NUMBER, reader.peek());
    assertThrows(NumberFormatException.class, () -> reader.nextLong());
    assertEquals(d, reader.nextDouble());
  }

  @Test
  public void testQuotedNumberWithEscape() throws IOException {
    JsonReader reader = new JsonReader(reader("[\"12\\u00334\"]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(STRING, reader.peek());
    assertEquals(1234, reader.nextInt());
  }

  @Test
  public void testMixedCaseLiterals() throws IOException {
    JsonReader reader = new JsonReader(reader("[True,TruE,False,FALSE,NULL,nulL]"));
    reader.beginArray();
    assertTrue(reader.nextBoolean());
    assertTrue(reader.nextBoolean());
    assertFalse(reader.nextBoolean());
    assertFalse(reader.nextBoolean());
    reader.nextNull();
    reader.nextNull();
    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testMissingValue() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextString());
    assertEquals("Expected value at line 1 column 6 path $.a\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testPrematureEndOfInput() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":true,"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertTrue(reader.nextBoolean());
    assertThrows(EOFException.class, () -> reader.nextName());
  }

  @Test
  public void testPrematurelyClosed() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":[]}"));
    reader.beginObject();
    reader.close();
    var e = assertThrows(IllegalStateException.class, () -> reader.nextName());
    assertEquals("JsonReader is closed", e.getMessage());

    JsonReader reader2 = new JsonReader(reader("{\"a\":[]}"));
    reader2.close();
    e = assertThrows(IllegalStateException.class, () -> reader2.beginObject());
    assertEquals("JsonReader is closed", e.getMessage());

    JsonReader reader3 = new JsonReader(reader("{\"a\":true}"));
    reader3.beginObject();
    String unused1 = reader3.nextName();
    JsonToken unused2 = reader3.peek();
    reader3.close();
    e = assertThrows(IllegalStateException.class, () -> reader3.nextBoolean());
    assertEquals("JsonReader is closed", e.getMessage());
  }

  @Test
  public void testNextFailuresDoNotAdvance() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":true}"));
    reader.beginObject();

    var e = assertThrows(IllegalStateException.class, () -> reader.nextString());
    assertUnexpectedStructureError(e, "a string", "NAME", "line 1 column 3 path $.");

    assertEquals("a", reader.nextName());

    e = assertThrows(IllegalStateException.class, () -> reader.nextName());
    assertUnexpectedStructureError(e, "a name", "BOOLEAN", "line 1 column 10 path $.a");

    e = assertThrows(IllegalStateException.class, () -> reader.beginArray());
    assertUnexpectedStructureError(e, "BEGIN_ARRAY", "BOOLEAN", "line 1 column 10 path $.a");

    e = assertThrows(IllegalStateException.class, () -> reader.endArray());
    assertUnexpectedStructureError(e, "END_ARRAY", "BOOLEAN", "line 1 column 10 path $.a");

    e = assertThrows(IllegalStateException.class, () -> reader.beginObject());
    assertUnexpectedStructureError(e, "BEGIN_OBJECT", "BOOLEAN", "line 1 column 10 path $.a");

    e = assertThrows(IllegalStateException.class, () -> reader.endObject());
    assertUnexpectedStructureError(e, "END_OBJECT", "BOOLEAN", "line 1 column 10 path $.a");

    assertTrue(reader.nextBoolean());

    e = assertThrows(IllegalStateException.class, () -> reader.nextString());
    assertUnexpectedStructureError(e, "a string", "END_OBJECT", "line 1 column 11 path $.a");

    e = assertThrows(IllegalStateException.class, () -> reader.nextName());
    assertUnexpectedStructureError(e, "a name", "END_OBJECT", "line 1 column 11 path $.a");

    e = assertThrows(IllegalStateException.class, () -> reader.beginArray());
    assertUnexpectedStructureError(e, "BEGIN_ARRAY", "END_OBJECT", "line 1 column 11 path $.a");

    e = assertThrows(IllegalStateException.class, () -> reader.endArray());
    assertUnexpectedStructureError(e, "END_ARRAY", "END_OBJECT", "line 1 column 11 path $.a");

    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
    reader.close();
  }

  @Test
  public void testIntegerMismatchFailuresDoNotAdvance() throws IOException {
    JsonReader reader = new JsonReader(reader("[1.5]"));
    reader.beginArray();
    assertThrows(NumberFormatException.class, () -> reader.nextInt());
    assertEquals(1.5d, reader.nextDouble());
    reader.endArray();
  }

  @Test
  public void testStringNullIsNotNull() throws IOException {
    JsonReader reader = new JsonReader(reader("[\"null\"]"));
    reader.beginArray();
    var e = assertThrows(IllegalStateException.class, () -> reader.nextNull());
    assertUnexpectedStructureError(e, "null", "STRING", "line 1 column 3 path $[0]");
  }

  @Test
  public void testNullLiteralIsNotAString() throws IOException {
    JsonReader reader = new JsonReader(reader("[null]"));
    reader.beginArray();
    var e = assertThrows(IllegalStateException.class, () -> reader.nextString());
    assertUnexpectedStructureError(e, "a string", "NULL", "line 1 column 6 path $[0]");
  }

  @Test
  public void testStrictNameValueSeparator() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\"=true}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextBoolean());
    assertStrictError(e, "line 1 column 6 path $.a");

    JsonReader reader2 = new JsonReader(reader("{\"a\"=>true}"));
    reader2.beginObject();

    assertEquals("a", reader2.nextName());

    e = assertThrows(MalformedJsonException.class, () -> reader2.nextBoolean());
    assertStrictError(e, "line 1 column 6 path $.a");
  }

  @Test
  public void testLenientNameValueSeparator() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\"=true}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertTrue(reader.nextBoolean());

    reader = new JsonReader(reader("{\"a\"=>true}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertTrue(reader.nextBoolean());
  }

  @Test
  public void testStrictNameValueSeparatorWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\"=true}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 6 path $.a");

    JsonReader reader2 = new JsonReader(reader("{\"a\"=>true}"));
    reader2.beginObject();
    assertEquals("a", reader2.nextName());

    e = assertThrows(MalformedJsonException.class, () -> reader2.skipValue());
    assertStrictError(e, "line 1 column 6 path $.a");
  }

  @Test
  public void testCommentsInStringValue() throws Exception {
    JsonReader reader = new JsonReader(reader("[\"// comment\"]"));
    reader.beginArray();
    assertEquals("// comment", reader.nextString());
    reader.endArray();

    reader = new JsonReader(reader("{\"a\":\"#someComment\"}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertEquals("#someComment", reader.nextString());
    reader.endObject();

    reader = new JsonReader(reader("{\"#//a\":\"#some //Comment\"}"));
    reader.beginObject();
    assertEquals("#//a", reader.nextName());
    assertEquals("#some //Comment", reader.nextString());
    reader.endObject();
  }

  @Test
  public void testStrictComments() throws IOException {
    JsonReader reader = new JsonReader(reader("[// comment \n true]"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextBoolean());
    assertStrictError(e, "line 1 column 3 path $[0]");

    JsonReader reader2 = new JsonReader(reader("[# comment \n true]"));
    reader2.beginArray();
    e = assertThrows(MalformedJsonException.class, () -> reader2.nextBoolean());
    assertStrictError(e, "line 1 column 3 path $[0]");

    JsonReader reader3 = new JsonReader(reader("[/* comment */ true]"));
    reader3.beginArray();
    e = assertThrows(MalformedJsonException.class, () -> reader3.nextBoolean());
    assertStrictError(e, "line 1 column 3 path $[0]");
  }

  @Test
  public void testLenientComments() throws IOException {
    JsonReader reader = new JsonReader(reader("[// comment \n true]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertTrue(reader.nextBoolean());

    reader = new JsonReader(reader("[# comment \n true]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertTrue(reader.nextBoolean());

    reader = new JsonReader(reader("[/* comment */ true]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertTrue(reader.nextBoolean());
  }

  @Test
  public void testStrictCommentsWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("[// comment \n true]"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 3 path $[0]");

    JsonReader reader2 = new JsonReader(reader("[# comment \n true]"));
    reader2.beginArray();
    e = assertThrows(MalformedJsonException.class, () -> reader2.skipValue());
    assertStrictError(e, "line 1 column 3 path $[0]");

    JsonReader reader3 = new JsonReader(reader("[/* comment */ true]"));
    reader3.beginArray();
    e = assertThrows(MalformedJsonException.class, () -> reader3.skipValue());
    assertStrictError(e, "line 1 column 3 path $[0]");
  }

  @Test
  public void testStrictUnquotedNames() throws IOException {
    JsonReader reader = new JsonReader(reader("{a:true}"));
    reader.beginObject();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextName());
    assertStrictError(e, "line 1 column 3 path $.");
  }

  @Test
  public void testLenientUnquotedNames() throws IOException {
    JsonReader reader = new JsonReader(reader("{a:true}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    assertEquals("a", reader.nextName());
  }

  @Test
  public void testStrictUnquotedNamesWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("{a:true}"));
    reader.beginObject();
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 3 path $.");
  }

  @Test
  public void testStrictSingleQuotedNames() throws IOException {
    JsonReader reader = new JsonReader(reader("{'a':true}"));
    reader.beginObject();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextName());
    assertStrictError(e, "line 1 column 3 path $.");
  }

  @Test
  public void testLenientSingleQuotedNames() throws IOException {
    JsonReader reader = new JsonReader(reader("{'a':true}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    assertEquals("a", reader.nextName());
  }

  @Test
  public void testStrictSingleQuotedNamesWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("{'a':true}"));
    reader.beginObject();
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 3 path $.");
  }

  @Test
  public void testStrictUnquotedStrings() throws IOException {
    JsonReader reader = new JsonReader(reader("[a]"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextString());
    assertStrictError(e, "line 1 column 2 path $[0]");
  }

  @Test
  public void testStrictUnquotedStringsWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("[a]"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 2 path $[0]");
  }

  @Test
  public void testLenientUnquotedStrings() throws IOException {
    JsonReader reader = new JsonReader(reader("[a]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals("a", reader.nextString());
  }

  @Test
  public void testStrictSingleQuotedStrings() throws IOException {
    JsonReader reader = new JsonReader(reader("['a']"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextString());
    assertStrictError(e, "line 1 column 3 path $[0]");
  }

  @Test
  public void testLenientSingleQuotedStrings() throws IOException {
    JsonReader reader = new JsonReader(reader("['a']"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals("a", reader.nextString());
  }

  @Test
  public void testStrictSingleQuotedStringsWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("['a']"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 3 path $[0]");
  }

  @Test
  public void testStrictSemicolonDelimitedArray() throws IOException {
    JsonReader reader = new JsonReader(reader("[true;true]"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextBoolean());
    assertStrictError(e, "line 1 column 2 path $[0]");
  }

  @Test
  public void testLenientSemicolonDelimitedArray() throws IOException {
    JsonReader reader = new JsonReader(reader("[true;true]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertTrue(reader.nextBoolean());
    assertTrue(reader.nextBoolean());
  }

  @Test
  public void testStrictSemicolonDelimitedArrayWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("[true;true]"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 2 path $[0]");
  }

  @Test
  public void testStrictSemicolonDelimitedNameValuePair() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":true;\"b\":true}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextBoolean());
    assertStrictError(e, "line 1 column 6 path $.a");
  }

  @Test
  public void testLenientSemicolonDelimitedNameValuePair() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":true;\"b\":true}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertTrue(reader.nextBoolean());
    assertEquals("b", reader.nextName());
  }

  @Test
  public void testStrictSemicolonDelimitedNameValuePairWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":true;\"b\":true}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 6 path $.a");
  }

  @Test
  public void testStrictUnnecessaryArraySeparators() throws IOException {
    // The following calls `nextNull()` because a lenient JsonReader would treat redundant array
    // separators as implicit JSON null

    JsonReader reader = new JsonReader(reader("[true,,true]"));
    reader.beginArray();
    assertTrue(reader.nextBoolean());
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextNull());
    assertStrictError(e, "line 1 column 8 path $[1]");

    JsonReader reader2 = new JsonReader(reader("[,true]"));
    reader2.beginArray();
    e = assertThrows(MalformedJsonException.class, () -> reader2.nextNull());
    assertStrictError(e, "line 1 column 3 path $[0]");

    JsonReader reader3 = new JsonReader(reader("[true,]"));
    reader3.beginArray();
    assertTrue(reader3.nextBoolean());
    e = assertThrows(MalformedJsonException.class, () -> reader3.nextNull());
    assertStrictError(e, "line 1 column 8 path $[1]");

    JsonReader reader4 = new JsonReader(reader("[,]"));
    reader4.beginArray();
    e = assertThrows(MalformedJsonException.class, () -> reader4.nextNull());
    assertStrictError(e, "line 1 column 3 path $[0]");
  }

  @Test
  public void testLenientUnnecessaryArraySeparators() throws IOException {
    JsonReader reader = new JsonReader(reader("[true,,true]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertTrue(reader.nextBoolean());
    // Redundant array separators are treated as implicit JSON null
    reader.nextNull();
    assertTrue(reader.nextBoolean());
    reader.endArray();

    reader = new JsonReader(reader("[,true]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    reader.nextNull();
    assertTrue(reader.nextBoolean());
    reader.endArray();

    reader = new JsonReader(reader("[true,]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertTrue(reader.nextBoolean());
    reader.nextNull();
    reader.endArray();

    reader = new JsonReader(reader("[,]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    reader.nextNull();
    reader.nextNull();
    reader.endArray();
  }

  @Test
  public void testStrictUnnecessaryArraySeparatorsWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("[true,,true]"));
    reader.beginArray();
    assertTrue(reader.nextBoolean());
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 8 path $[1]");

    JsonReader reader2 = new JsonReader(reader("[,true]"));
    reader2.beginArray();
    e = assertThrows(MalformedJsonException.class, () -> reader2.skipValue());
    assertStrictError(e, "line 1 column 3 path $[0]");

    JsonReader reader3 = new JsonReader(reader("[true,]"));
    reader3.beginArray();
    assertTrue(reader3.nextBoolean());
    e = assertThrows(MalformedJsonException.class, () -> reader3.skipValue());
    assertStrictError(e, "line 1 column 8 path $[1]");

    JsonReader reader4 = new JsonReader(reader("[,]"));
    reader4.beginArray();
    e = assertThrows(MalformedJsonException.class, () -> reader4.skipValue());
    assertStrictError(e, "line 1 column 3 path $[0]");
  }

  @Test
  public void testStrictMultipleTopLevelValues() throws IOException {
    JsonReader reader = new JsonReader(reader("[] []"));
    reader.beginArray();
    reader.endArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.peek());
    assertStrictError(e, "line 1 column 5 path $");
  }

  @Test
  public void testLenientMultipleTopLevelValues() throws IOException {
    JsonReader reader = new JsonReader(reader("[] true {}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    reader.endArray();
    assertTrue(reader.nextBoolean());
    reader.beginObject();
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testStrictMultipleTopLevelValuesWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("[] []"));
    reader.beginArray();
    reader.endArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 5 path $");
  }

  @Test
  public void testTopLevelValueTypes() throws IOException {
    JsonReader reader1 = new JsonReader(reader("true"));
    assertTrue(reader1.nextBoolean());
    assertEquals(JsonToken.END_DOCUMENT, reader1.peek());

    JsonReader reader2 = new JsonReader(reader("false"));
    assertFalse(reader2.nextBoolean());
    assertEquals(JsonToken.END_DOCUMENT, reader2.peek());

    JsonReader reader3 = new JsonReader(reader("null"));
    assertEquals(JsonToken.NULL, reader3.peek());
    reader3.nextNull();
    assertEquals(JsonToken.END_DOCUMENT, reader3.peek());

    JsonReader reader4 = new JsonReader(reader("123"));
    assertEquals(123, reader4.nextInt());
    assertEquals(JsonToken.END_DOCUMENT, reader4.peek());

    JsonReader reader5 = new JsonReader(reader("123.4"));
    assertEquals(123.4, reader5.nextDouble());
    assertEquals(JsonToken.END_DOCUMENT, reader5.peek());

    JsonReader reader6 = new JsonReader(reader("\"a\""));
    assertEquals("a", reader6.nextString());
    assertEquals(JsonToken.END_DOCUMENT, reader6.peek());
  }

  @Test
  public void testTopLevelValueTypeWithSkipValue() throws IOException {
    JsonReader reader = new JsonReader(reader("true"));
    reader.skipValue();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testStrictNonExecutePrefix() {
    JsonReader reader = new JsonReader(reader(")]}'\n []"));
    var e = assertThrows(MalformedJsonException.class, () -> reader.beginArray());
    assertStrictError(e, "line 1 column 1 path $");
  }

  @Test
  public void testStrictNonExecutePrefixWithSkipValue() {
    JsonReader reader = new JsonReader(reader(")]}'\n []"));
    var e = assertThrows(MalformedJsonException.class, () -> reader.skipValue());
    assertStrictError(e, "line 1 column 1 path $");
  }

  @Test
  public void testLenientNonExecutePrefix() throws IOException {
    JsonReader reader = new JsonReader(reader(")]}'\n []"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testLenientNonExecutePrefixWithLeadingWhitespace() throws IOException {
    JsonReader reader = new JsonReader(reader("\r\n \t)]}'\n []"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testLenientPartialNonExecutePrefix() throws IOException {
    JsonReader reader = new JsonReader(reader(")]}' []"));
    reader.setStrictness(Strictness.LENIENT);
    assertEquals(")", reader.nextString());
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextString());
    assertEquals("Unexpected value at line 1 column 3 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testBomIgnoredAsFirstCharacterOfDocument() throws IOException {
    JsonReader reader = new JsonReader(reader("\ufeff[]"));
    reader.beginArray();
    reader.endArray();
  }

  @Test
  public void testBomForbiddenAsOtherCharacterInDocument() throws IOException {
    JsonReader reader = new JsonReader(reader("[\ufeff]"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.endArray());
    assertStrictError(e, "line 1 column 2 path $[0]");
  }

  @Test
  public void testRepeatedBom() throws IOException {
    JsonReader reader = new JsonReader(new ChunkLimitingReader("\ufeff\ufefffoo", 2));
    reader.setStrictness(Strictness.LENIENT);
    assertEquals("\ufefffoo", reader.nextString());
  }

  @SuppressWarnings("UngroupedOverloads")
  @Test
  public void testFailWithPosition() throws IOException {
    testFailWithPosition("Expected value at line 6 column 5 path $[1]", "[\n\n\n\n\n\"a\",}]");
  }

  @Test
  public void testFailWithPositionGreaterThanBufferSize() throws IOException {
    String spaces = repeat(' ', 8192);
    testFailWithPosition(
        "Expected value at line 6 column 5 path $[1]", "[\n\n" + spaces + "\n\n\n\"a\",}]");
  }

  @Test
  public void testFailWithPositionOverSlashSlashEndOfLineComment() throws IOException {
    testFailWithPosition(
        "Expected value at line 5 column 6 path $[1]", "\n// foo\n\n//bar\r\n[\"a\",}");
  }

  @Test
  public void testFailWithPositionOverHashEndOfLineComment() throws IOException {
    testFailWithPosition(
        "Expected value at line 5 column 6 path $[1]", "\n# foo\n\n#bar\r\n[\"a\",}");
  }

  @Test
  public void testFailWithPositionOverCStyleComment() throws IOException {
    testFailWithPosition(
        "Expected value at line 6 column 12 path $[1]", "\n\n/* foo\n*\n*\r\nbar */[\"a\",}");
  }

  @Test
  public void testFailWithPositionOverQuotedString() throws IOException {
    testFailWithPosition(
        "Expected value at line 5 column 3 path $[1]", "[\"foo\nbar\r\nbaz\n\",\n  }");
  }

  @Test
  public void testFailWithPositionOverUnquotedString() throws IOException {
    testFailWithPosition("Expected value at line 5 column 2 path $[1]", "[\n\nabcd\n\n,}");
  }

  @Test
  public void testFailWithEscapedNewlineCharacter() throws IOException {
    testFailWithPosition("Expected value at line 5 column 3 path $[1]", "[\n\n\"\\\n\n\",}");
  }

  @Test
  public void testFailWithPositionIsOffsetByBom() throws IOException {
    testFailWithPosition("Expected value at line 1 column 6 path $[1]", "\ufeff[\"a\",}]");
  }

  private static void testFailWithPosition(String message, String json) throws IOException {
    // Validate that it works reading the string normally.
    JsonReader reader1 = new JsonReader(reader(json));
    reader1.setStrictness(Strictness.LENIENT);
    reader1.beginArray();
    String unused1 = reader1.nextString();
    var e = assertThrows(MalformedJsonException.class, () -> reader1.peek());
    assertEquals(message
                + "\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());

    // Also validate that it works when skipping.
    JsonReader reader2 = new JsonReader(reader(json));
    reader2.setStrictness(Strictness.LENIENT);
    reader2.beginArray();
    reader2.skipValue();
    e = assertThrows(MalformedJsonException.class, () -> reader2.peek());
    assertEquals(message
                + "\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testFailWithPositionDeepPath() throws IOException {
    JsonReader reader = new JsonReader(reader("[1,{\"a\":[2,3,}"));
    reader.beginArray();
    int unused1 = reader.nextInt();
    reader.beginObject();
    String unused2 = reader.nextName();
    reader.beginArray();
    int unused3 = reader.nextInt();
    int unused4 = reader.nextInt();
    var e = assertThrows(MalformedJsonException.class, () -> reader.peek());
    assertEquals("Expected value at line 1 column 14 path $[1].a[2]\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testStrictVeryLongNumber() throws IOException {
    JsonReader reader = new JsonReader(reader("[0." + repeat('9', 8192) + "]"));
    reader.beginArray();
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextDouble());
    assertStrictError(e, "line 1 column 2 path $[0]");
  }

  @Test
  public void testLenientVeryLongNumber() throws IOException {
    JsonReader reader = new JsonReader(reader("[0." + repeat('9', 8192) + "]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(JsonToken.STRING, reader.peek());
    assertEquals(1d, reader.nextDouble());
    reader.endArray();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testVeryLongUnquotedLiteral() throws IOException {
    String literal = "a" + repeat('b', 8192) + "c";
    JsonReader reader = new JsonReader(reader("[" + literal + "]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(literal, reader.nextString());
    reader.endArray();
  }

  @Test
  public void testDeeplyNestedArrays() throws IOException {
    // this is nested 40 levels deep; Gson is tuned for nesting is 30 levels deep or fewer
    JsonReader reader =
        new JsonReader(
            reader(
                "[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]"));
    for (int i = 0; i < 40; i++) {
      reader.beginArray();
    }
    assertEquals("$[0][0][0][0][0][0][0][0][0][0][0][0][0][0][0]"
                + "[0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0][0]", reader.getPath());
    for (int i = 0; i < 40; i++) {
      reader.endArray();
    }
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testDeeplyNestedObjects() throws IOException {
    // Build a JSON document structured like {"a":{"a":{"a":{"a":true}}}}, but 40 levels deep
    String json = "true";
    for (int i = 0; i < 40; i++) {
      json = String.format("{\"a\":%s}", json);
    }

    JsonReader reader = new JsonReader(reader(json));
    for (int i = 0; i < 40; i++) {
      reader.beginObject();
      assertEquals("a", reader.nextName());
    }
    assertEquals("$.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a"
                + ".a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a.a", reader.getPath());
    assertTrue(reader.nextBoolean());
    for (int i = 0; i < 40; i++) {
      reader.endObject();
    }
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testNestingLimitDefault() throws IOException {
    int defaultLimit = JsonReader.DEFAULT_NESTING_LIMIT;
    String json = repeat('[', defaultLimit + 1);
    JsonReader reader = new JsonReader(reader(json));
    assertEquals(defaultLimit, reader.getNestingLimit());

    for (int i = 0; i < defaultLimit; i++) {
      reader.beginArray();
    }
    MalformedJsonException e =
        assertThrows(MalformedJsonException.class, () -> reader.beginArray());
    assertEquals("Nesting limit "
                + defaultLimit
                + " reached at line 1 column "
                + (defaultLimit + 2)
                + " path $"
                + "[0]".repeat(defaultLimit), e.getMessage());
  }

  // Note: The column number reported in the expected exception messages is slightly off and points
  // behind instead of directly at the '[' or '{'
  @Test
  public void testNestingLimit() throws IOException {
    JsonReader reader = new JsonReader(reader("[{\"a\":1}]"));
    reader.setNestingLimit(2);
    assertEquals(2, reader.getNestingLimit());
    reader.beginArray();
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertEquals(1, reader.nextInt());
    reader.endObject();
    reader.endArray();

    JsonReader reader2 = new JsonReader(reader("[{\"a\":[]}]"));
    reader2.setNestingLimit(2);
    reader2.beginArray();
    reader2.beginObject();
    assertEquals("a", reader2.nextName());
    MalformedJsonException e =
        assertThrows(MalformedJsonException.class, () -> reader2.beginArray());
    assertEquals("Nesting limit 2 reached at line 1 column 8 path $[0].a", e.getMessage());

    JsonReader reader3 = new JsonReader(reader("[]"));
    reader3.setNestingLimit(0);
    e = assertThrows(MalformedJsonException.class, () -> reader3.beginArray());
    assertEquals("Nesting limit 0 reached at line 1 column 2 path $", e.getMessage());

    JsonReader reader4 = new JsonReader(reader("[]"));
    reader4.setNestingLimit(0);
    // Currently also checked when skipping values
    e = assertThrows(MalformedJsonException.class, () -> reader4.skipValue());
    assertEquals("Nesting limit 0 reached at line 1 column 2 path $", e.getMessage());

    JsonReader reader5 = new JsonReader(reader("1"));
    reader5.setNestingLimit(0);
    // Reading value other than array or object should be allowed
    assertEquals(1, reader5.nextInt());

    // Test multiple top-level arrays
    JsonReader reader6 = new JsonReader(reader("[] [[]]"));
    reader6.setStrictness(Strictness.LENIENT);
    reader6.setNestingLimit(1);
    reader6.beginArray();
    reader6.endArray();
    reader6.beginArray();
    e = assertThrows(MalformedJsonException.class, () -> reader6.beginArray());
    assertEquals("Nesting limit 1 reached at line 1 column 6 path $[0]", e.getMessage());

    JsonReader reader7 = new JsonReader(reader("[]"));
    IllegalArgumentException argException =
        assertThrows(IllegalArgumentException.class, () -> reader7.setNestingLimit(-1));
    assertEquals("Invalid nesting limit: -1", argException.getMessage());
  }

  // http://code.google.com/p/google-gson/issues/detail?id=409
  @Test
  public void testStringEndingInSlash() {
    JsonReader reader = new JsonReader(reader("/"));
    reader.setStrictness(Strictness.LENIENT);
    var e = assertThrows(MalformedJsonException.class, () -> reader.peek());
    assertEquals("Expected value at line 1 column 1 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testDocumentWithCommentEndingInSlash() {
    JsonReader reader = new JsonReader(reader("/* foo *//"));
    reader.setStrictness(Strictness.LENIENT);
    var e = assertThrows(MalformedJsonException.class, () -> reader.peek());
    assertEquals("Expected value at line 1 column 10 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testStringWithLeadingSlash() {
    JsonReader reader = new JsonReader(reader("/x"));
    reader.setStrictness(Strictness.LENIENT);
    var e = assertThrows(MalformedJsonException.class, () -> reader.peek());
    assertEquals("Expected value at line 1 column 1 path $\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testUnterminatedObject() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":\"android\"x"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertEquals("android", reader.nextString());
    var e = assertThrows(MalformedJsonException.class, () -> reader.peek());
    assertEquals("Unterminated object at line 1 column 16 path $.a\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testVeryLongQuotedString() throws IOException {
    char[] stringChars = new char[1024 * 16];
    Arrays.fill(stringChars, 'x');
    String string = new String(stringChars);
    String json = "[\"" + string + "\"]";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginArray();
    assertEquals(string, reader.nextString());
    reader.endArray();
  }

  @Test
  public void testVeryLongUnquotedString() throws IOException {
    char[] stringChars = new char[1024 * 16];
    Arrays.fill(stringChars, 'x');
    String string = new String(stringChars);
    String json = "[" + string + "]";
    JsonReader reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(string, reader.nextString());
    reader.endArray();
  }

  @Test
  public void testVeryLongUnterminatedString() throws IOException {
    char[] stringChars = new char[1024 * 16];
    Arrays.fill(stringChars, 'x');
    String string = new String(stringChars);
    String json = "[" + string;
    JsonReader reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(string, reader.nextString());
    assertThrows(EOFException.class, () -> reader.peek());
  }

  @Test
  public void testSkipVeryLongUnquotedString() throws IOException {
    JsonReader reader = new JsonReader(reader("[" + repeat('x', 8192) + "]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    reader.skipValue();
    reader.endArray();
  }

  @Test
  public void testSkipTopLevelUnquotedString() throws IOException {
    JsonReader reader = new JsonReader(reader(repeat('x', 8192)));
    reader.setStrictness(Strictness.LENIENT);
    reader.skipValue();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testSkipVeryLongQuotedString() throws IOException {
    JsonReader reader = new JsonReader(reader("[\"" + repeat('x', 8192) + "\"]"));
    reader.beginArray();
    reader.skipValue();
    reader.endArray();
  }

  @Test
  public void testSkipTopLevelQuotedString() throws IOException {
    JsonReader reader = new JsonReader(reader("\"" + repeat('x', 8192) + "\""));
    reader.setStrictness(Strictness.LENIENT);
    reader.skipValue();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testStringAsNumberWithTruncatedExponent() throws IOException {
    JsonReader reader = new JsonReader(reader("[123e]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(STRING, reader.peek());
  }

  @Test
  public void testStringAsNumberWithDigitAndNonDigitExponent() throws IOException {
    JsonReader reader = new JsonReader(reader("[123e4b]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(STRING, reader.peek());
  }

  @Test
  public void testStringAsNumberWithNonDigitExponent() throws IOException {
    JsonReader reader = new JsonReader(reader("[123eb]"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(STRING, reader.peek());
  }

  @Test
  public void testEmptyStringName() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"\":true}"));
    reader.setStrictness(Strictness.LENIENT);
    assertEquals(BEGIN_OBJECT, reader.peek());
    reader.beginObject();
    assertEquals(NAME, reader.peek());
    assertEquals("", reader.nextName());
    assertEquals(JsonToken.BOOLEAN, reader.peek());
    assertTrue(reader.nextBoolean());
    assertEquals(JsonToken.END_OBJECT, reader.peek());
    reader.endObject();
    assertEquals(JsonToken.END_DOCUMENT, reader.peek());
  }

  @Test
  public void testStrictExtraCommasInMaps() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":\"b\",}"));
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertEquals("b", reader.nextString());
    var e = assertThrows(MalformedJsonException.class, () -> reader.peek());
    assertEquals("Expected name at line 1 column 11 path $.a\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  @Test
  public void testLenientExtraCommasInMaps() throws IOException {
    JsonReader reader = new JsonReader(reader("{\"a\":\"b\",}"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginObject();
    assertEquals("a", reader.nextName());
    assertEquals("b", reader.nextString());
    var e = assertThrows(MalformedJsonException.class, () -> reader.peek());
    assertEquals("Expected name at line 1 column 11 path $.a\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  private static String repeat(char c, int count) {
    char[] array = new char[count];
    Arrays.fill(array, c);
    return new String(array);
  }

  @Test
  public void testMalformedDocuments() throws IOException {
    assertDocument("{]", BEGIN_OBJECT, MalformedJsonException.class);
    assertDocument("{,", BEGIN_OBJECT, MalformedJsonException.class);
    assertDocument("{{", BEGIN_OBJECT, MalformedJsonException.class);
    assertDocument("{[", BEGIN_OBJECT, MalformedJsonException.class);
    assertDocument("{:", BEGIN_OBJECT, MalformedJsonException.class);
    assertDocument("{\"name\",", BEGIN_OBJECT, NAME, MalformedJsonException.class);
    assertDocument("{\"name\",", BEGIN_OBJECT, NAME, MalformedJsonException.class);
    assertDocument("{\"name\":}", BEGIN_OBJECT, NAME, MalformedJsonException.class);
    assertDocument("{\"name\"::", BEGIN_OBJECT, NAME, MalformedJsonException.class);
    assertDocument("{\"name\":,", BEGIN_OBJECT, NAME, MalformedJsonException.class);
    assertDocument("{\"name\"=}", BEGIN_OBJECT, NAME, MalformedJsonException.class);
    assertDocument("{\"name\"=>}", BEGIN_OBJECT, NAME, MalformedJsonException.class);
    assertDocument(
        "{\"name\"=>\"string\":", BEGIN_OBJECT, NAME, STRING, MalformedJsonException.class);
    assertDocument(
        "{\"name\"=>\"string\"=", BEGIN_OBJECT, NAME, STRING, MalformedJsonException.class);
    assertDocument(
        "{\"name\"=>\"string\"=>", BEGIN_OBJECT, NAME, STRING, MalformedJsonException.class);
    assertDocument("{\"name\"=>\"string\",", BEGIN_OBJECT, NAME, STRING, EOFException.class);
    assertDocument("{\"name\"=>\"string\",\"name\"", BEGIN_OBJECT, NAME, STRING, NAME);
    assertDocument("[}", BEGIN_ARRAY, MalformedJsonException.class);
    assertDocument("[,]", BEGIN_ARRAY, NULL, NULL, END_ARRAY);
    assertDocument("{", BEGIN_OBJECT, EOFException.class);
    assertDocument("{\"name\"", BEGIN_OBJECT, NAME, EOFException.class);
    assertDocument("{\"name\",", BEGIN_OBJECT, NAME, MalformedJsonException.class);
    assertDocument("{'name'", BEGIN_OBJECT, NAME, EOFException.class);
    assertDocument("{'name',", BEGIN_OBJECT, NAME, MalformedJsonException.class);
    assertDocument("{name", BEGIN_OBJECT, NAME, EOFException.class);
    assertDocument("[", BEGIN_ARRAY, EOFException.class);
    assertDocument("[string", BEGIN_ARRAY, STRING, EOFException.class);
    assertDocument("[\"string\"", BEGIN_ARRAY, STRING, EOFException.class);
    assertDocument("['string'", BEGIN_ARRAY, STRING, EOFException.class);
    assertDocument("[123", BEGIN_ARRAY, NUMBER, EOFException.class);
    assertDocument("[123,", BEGIN_ARRAY, NUMBER, EOFException.class);
    assertDocument("{\"name\":123", BEGIN_OBJECT, NAME, NUMBER, EOFException.class);
    assertDocument("{\"name\":123,", BEGIN_OBJECT, NAME, NUMBER, EOFException.class);
    assertDocument("{\"name\":\"string\"", BEGIN_OBJECT, NAME, STRING, EOFException.class);
    assertDocument("{\"name\":\"string\",", BEGIN_OBJECT, NAME, STRING, EOFException.class);
    assertDocument("{\"name\":'string'", BEGIN_OBJECT, NAME, STRING, EOFException.class);
    assertDocument("{\"name\":'string',", BEGIN_OBJECT, NAME, STRING, EOFException.class);
    assertDocument("{\"name\":false", BEGIN_OBJECT, NAME, BOOLEAN, EOFException.class);
    assertDocument("{\"name\":false,,", BEGIN_OBJECT, NAME, BOOLEAN, MalformedJsonException.class);
  }

  /**
   * This test behaves slightly differently in Gson 2.2 and earlier. It fails during peek rather
   * than during nextString().
   */
  @Test
  public void testUnterminatedStringFailure() throws IOException {
    JsonReader reader = new JsonReader(reader("[\"string"));
    reader.setStrictness(Strictness.LENIENT);
    reader.beginArray();
    assertEquals(JsonToken.STRING, reader.peek());
    var e = assertThrows(MalformedJsonException.class, () -> reader.nextString());
    assertEquals("Unterminated string at line 1 column 9 path $[0]\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", e.getMessage());
  }

  /** Regression test for an issue with buffer filling and consumeNonExecutePrefix. */
  @Test
  public void testReadAcrossBuffers() throws IOException {
    StringBuilder sb = new StringBuilder("#");
    for (int i = 0; i < JsonReader.BUFFER_SIZE - 3; i++) {
      sb.append(' ');
    }
    sb.append("\n)]}'\n3");
    JsonReader reader = new JsonReader(reader(sb.toString()));
    reader.setStrictness(Strictness.LENIENT);
    JsonToken token = reader.peek();
    assertEquals(JsonToken.NUMBER, token);
  }

  private static void assertStrictError(MalformedJsonException exception, String expectedLocation) {
    assertEquals("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON at "
                + expectedLocation
                + "\n"
                + "See https://github.com/google/gson/blob/main/Troubleshooting.md#malformed-json", exception.getMessage());
  }

  private static void assertUnexpectedStructureError(
      IllegalStateException exception,
      String expectedToken,
      String actualToken,
      String expectedLocation) {
    String troubleshootingId =
        actualToken.equals("NULL") ? "adapter-not-null-safe" : "unexpected-json-structure";
    assertEquals("Expected "
                + expectedToken
                + " but was "
                + actualToken
                + " at "
                + expectedLocation
                + "\nSee https://github.com/google/gson/blob/main/Troubleshooting.md#"
                + troubleshootingId, exception.getMessage());
  }

  private static void assertDocument(String document, Object... expectations) throws IOException {
    JsonReader reader = new JsonReader(reader(document));
    reader.setStrictness(Strictness.LENIENT);
    for (Object expectation : expectations) {
      if (expectation instanceof JsonToken) {
        switch ((JsonToken) expectation) {
          case BEGIN_OBJECT:
            reader.beginObject();
            break;
          case BEGIN_ARRAY:
            reader.beginArray();
            break;
          case END_OBJECT:
            reader.endObject();
            break;
          case END_ARRAY:
            reader.endArray();
            break;
          case NAME:
            assertEquals("name", reader.nextName());
            break;
          case BOOLEAN:
            assertFalse(reader.nextBoolean());
            break;
          case STRING:
            assertEquals("string", reader.nextString());
            break;
          case NUMBER:
            assertEquals(123, reader.nextInt());
            break;
          case NULL:
            reader.nextNull();
            break;
          default:
            throw new AssertionError("Unsupported expectation value: " + expectation);
        }
      } else if (expectation instanceof Class
          && Exception.class.isAssignableFrom((Class<?>) expectation)) {
        var expected = assertThrows(Exception.class, () -> reader.peek());
        assertEquals((Class<?>) expectation, expected.getClass());
      } else {
        throw new AssertionError("Unsupported expectation value: " + expectation);
      }
    }
  }

  @Test
  public void testCharacterOffset_tokens() throws IOException {
    String json = "{\"a\":[2,true,false,null,\"b\",{\"c\":\"d\"},[3]]}";
    JsonReader reader = new JsonReader(reader(json));
    assertEquals(0, reader.getCharacterOffset());
    reader.beginObject();
    assertEquals(1, reader.getCharacterOffset());
    assertEquals("a", reader.nextName());
    assertEquals(4, reader.getCharacterOffset());
    reader.beginArray();
    assertEquals(6, reader.getCharacterOffset());
    assertEquals(2, reader.nextInt());
    assertEquals(7, reader.getCharacterOffset());
    assertTrue(reader.nextBoolean());
    assertEquals(12, reader.getCharacterOffset());
    assertFalse(reader.nextBoolean());
    assertEquals(18, reader.getCharacterOffset());
    reader.nextNull();
    assertEquals(23, reader.getCharacterOffset());
    assertEquals("b", reader.nextString());
    assertEquals(27, reader.getCharacterOffset());
    reader.beginObject();
    assertEquals(29, reader.getCharacterOffset());
    assertEquals("c", reader.nextName());
    assertEquals(32, reader.getCharacterOffset());
    assertEquals("d", reader.nextString());
    assertEquals(36, reader.getCharacterOffset());
    reader.endObject();
    assertEquals(37, reader.getCharacterOffset());
    reader.beginArray();
    assertEquals(39, reader.getCharacterOffset());
    assertEquals(3, reader.nextInt());
    assertEquals(40, reader.getCharacterOffset());
    reader.endArray();
    assertEquals(41, reader.getCharacterOffset());
    reader.endArray();
    assertEquals(42, reader.getCharacterOffset());
    reader.endObject();
    assertEquals(43, reader.getCharacterOffset());
    assertEquals(json.length(), reader.getCharacterOffset());
  }

  @Test
  public void testCharacterOffset_escapes() throws IOException {
    String json = "\"hello\\nworld\\u0041\"";
    JsonReader reader = new JsonReader(reader(json));
    assertEquals(0, reader.getCharacterOffset());
    assertEquals("hello\nworldA", reader.nextString());
    assertEquals(json.length(), reader.getCharacterOffset());
  }

  @Test
  public void testCharacterOffset_bom() throws IOException {
    String json = "\ufeff[123]";
    JsonReader reader = new JsonReader(reader(json));
    assertEquals(0, reader.getCharacterOffset());
    reader.beginArray();
    assertEquals(2, reader.getCharacterOffset());
    assertEquals(123, reader.nextInt());
    assertEquals(5, reader.getCharacterOffset());
    reader.endArray();
    assertEquals(6, reader.getCharacterOffset());
    assertEquals(json.length(), reader.getCharacterOffset());
  }

  @Test
  public void testCharacterOffset_multiBuffer() throws IOException {
    int count = 2000;
    StringBuilder sb = new StringBuilder("[");
    for (int i = 0; i < count; i++) {
      if (i > 0) {
        sb.append(",");
      }
      sb.append("1");
    }
    sb.append("]");
    String json = sb.toString();

    JsonReader reader = new JsonReader(reader(json));
    assertEquals(0, reader.getCharacterOffset());
    reader.beginArray();
    assertEquals(1, reader.getCharacterOffset());
    for (int i = 0; i < count; i++) {
      assertEquals(1, reader.nextInt());
      assertEquals(2 + 2 * i, reader.getCharacterOffset());
    }
    reader.endArray();
    assertEquals(json.length(), reader.getCharacterOffset());
  }

  @Test
  public void testCharacterOffset_chunkedReader() throws IOException {
    String json = "{\"key\": [1, 2, 3], \"nested\": {\"flag\": true}}";
    for (int chunkSize : new int[] {1, 2, 3, 5, 10}) {
      JsonReader reader = new JsonReader(new ChunkLimitingReader(json, chunkSize));
      reader.beginObject();
      assertEquals(1, reader.getCharacterOffset());
      assertEquals("key", reader.nextName());
      assertEquals(6, reader.getCharacterOffset());
      reader.beginArray();
      assertEquals(9, reader.getCharacterOffset());
      assertEquals(1, reader.nextInt());
      assertEquals(10, reader.getCharacterOffset());
      assertEquals(2, reader.nextInt());
      assertEquals(13, reader.getCharacterOffset());
      assertEquals(3, reader.nextInt());
      assertEquals(16, reader.getCharacterOffset());
      reader.endArray();
      assertEquals(17, reader.getCharacterOffset());
      assertEquals("nested", reader.nextName());
      assertEquals(27, reader.getCharacterOffset());
      reader.beginObject();
      assertEquals(30, reader.getCharacterOffset());
      assertEquals("flag", reader.nextName());
      assertEquals(36, reader.getCharacterOffset());
      assertTrue(reader.nextBoolean());
      assertEquals(42, reader.getCharacterOffset());
      reader.endObject();
      assertEquals(43, reader.getCharacterOffset());
      reader.endObject();
      assertEquals(44, reader.getCharacterOffset());
      assertEquals(json.length(), reader.getCharacterOffset());
    }
  }

  @Test
  public void testCharacterOffset_commentsAndWhitespace() throws IOException {
    String json = "/* comment */ {\n  // line comment\n  \"a\": # hash comment\n  123\n}";
    JsonReader reader = new JsonReader(reader(json));
    reader.setStrictness(Strictness.LENIENT);
    assertEquals(0, reader.getCharacterOffset());
    reader.beginObject();
    assertEquals(15, reader.getCharacterOffset());
    assertEquals("a", reader.nextName());
    assertEquals(39, reader.getCharacterOffset());
    assertEquals(123, reader.nextInt());
    reader.endObject();
    assertEquals(json.length(), reader.getCharacterOffset());
  }

  @Test
  public void testCharacterOffset_skipValue() throws IOException {
    String json = "{\"skipMe\": [1, 2, {\"nested\": \"value\"}], \"keep\": 42}";
    JsonReader reader = new JsonReader(reader(json));
    reader.beginObject();
    assertEquals("skipMe", reader.nextName());
    reader.skipValue();
    assertEquals(38, reader.getCharacterOffset());
    assertEquals("keep", reader.nextName());
    assertEquals(42, reader.nextInt());
    reader.endObject();
    assertEquals(json.length(), reader.getCharacterOffset());
  }

  /** Returns a reader that returns one character at a time. */
  private static Reader reader(String s) {
    /* if (true) */ return new StringReader(s);
    /* return new Reader() {
      int position = 0;
      @Override public int read(char[] buffer, int offset, int count) throws IOException {
        if (position == s.length()) {
          return -1;
        } else if (count > 0) {
          buffer[offset] = s.charAt(position++);
          return 1;
        } else {
          throw new IllegalArgumentException();
        }
      }
      @Override public void close() throws IOException {
      }
    }; */
  }

  private static class ChunkLimitingReader extends Reader {
    private final Reader delegate;
    private final int maxCharsPerRead;

    ChunkLimitingReader(Reader in, int maxCharsPerRead) {
      this.delegate = in;
      this.maxCharsPerRead = maxCharsPerRead;
    }

    ChunkLimitingReader(String s, int maxCharsPerRead) {
      this(new StringReader(s), maxCharsPerRead);
    }

    @Override
    public int read(char[] cbuf, int off, int len) throws IOException {
      int limitedLen = Math.min(len, maxCharsPerRead);
      return delegate.read(cbuf, off, limitedLen);
    }

    @Override
    public void close() {}
  }

  /** Used by {@link #testJsonStringReading}. */
  @FunctionalInterface
  private interface JsonStringReaderFactory {
    /**
     * Creates a JSON reader whose JSON data contains the given string value as next token.
     *
     * @param jsonStringValue the JSON string value, including surrounding quotation marks
     * @param strictness strictness for the created JSON reader
     * @param appendSuffix when wrapping the JSON string value (e.g. when treating it as object
     *     member name), whether to append a suffix to make the JSON complete and valid; a test
     *     might use {@code false} to check how incomplete strings are handled
     */
    JsonReader create(String jsonStringValue, Strictness strictness, boolean appendSuffix)
        throws IOException;

    default JsonReader create(String jsonStringValue, Strictness strictness) throws IOException {
      return create(jsonStringValue, strictness, true);
    }
  }

  /** Used by {@link #testJsonStringReading}. */
  private interface JsonStringConsumer {
    /**
     * Calls one of the {@code JsonReader} methods for consuming a JSON string (value or object
     * member name) and returns the result.
     */
    String consume(JsonReader jsonReader) throws IOException;
  }

  /**
   * Tests behavior when reading a JSON string (value or object member name).
   *
   * @param isConsumerSkipping whether the {@code consumer} is skipping the value, e.g. by calling
   *     {@link JsonReader#skipValue()}, and the result should therefore not be compared against an
   *     expected value
   */
  private void testJsonStringReading(
      JsonStringReaderFactory jsonReaderFactory,
      JsonStringConsumer consumer,
      boolean isConsumerSkipping)
      throws IOException {
    // Empty string
    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader = jsonReaderFactory.create("\"\"", strictness);
      String result = consumer.consume(jsonReader);
      if (!isConsumerSkipping) {
        assertEquals("", result);
      }
    }

    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader = jsonReaderFactory.create("\"abc\"", strictness);
      String result = consumer.consume(jsonReader);
      if (!isConsumerSkipping) {
        assertEquals("abc", result);
      }
    }

    // Single quoted (allowed)
    for (Strictness strictness : new Strictness[] {Strictness.LENIENT}) {
      JsonReader jsonReader = jsonReaderFactory.create("'abc'", strictness);
      String result = consumer.consume(jsonReader);
      if (!isConsumerSkipping) {
        assertEquals("abc", result);
      }
    }

    // Single quoted (rejected)
    for (Strictness strictness : new Strictness[] {Strictness.LEGACY_STRICT, Strictness.STRICT}) {
      JsonReader jsonReader = jsonReaderFactory.create("'abc'", strictness);
      var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
      assertTrue(e.getMessage().startsWith("Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON "));
    }

    // Missing closing double quote
    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader = jsonReaderFactory.create("\"abc", strictness, false);
      var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
      assertTrue(e.getMessage().startsWith("Unterminated string "));
    }

    // Missing closing single quote
    for (Strictness strictness : new Strictness[] {Strictness.LENIENT}) {
      JsonReader jsonReader = jsonReaderFactory.create("'abc", strictness, false);
      var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
      assertTrue(e.getMessage().startsWith("Unterminated string "));
    }

    // Mismatching closing single quote
    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader = jsonReaderFactory.create("\"abc'", strictness, false);
      var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
      assertTrue(e.getMessage().startsWith("Unterminated string "));
    }

    // Mismatching closing double quote
    for (Strictness strictness : new Strictness[] {Strictness.LENIENT}) {
      JsonReader jsonReader = jsonReaderFactory.create("'abc\"", strictness, false);
      var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
      assertTrue(e.getMessage().startsWith("Unterminated string "));
    }

    // Control char (allowed)
    for (Strictness strictness : new Strictness[] {Strictness.LENIENT}) {
      JsonReader jsonReader = jsonReaderFactory.create("\"abc\0de\"", strictness);
      String result = consumer.consume(jsonReader);
      if (!isConsumerSkipping) {
        assertEquals("abc\0de", result);
      }
    }

    // Control char line break (allowed)
    for (Strictness strictness : new Strictness[] {Strictness.LENIENT, Strictness.LEGACY_STRICT}) {
      JsonReader jsonReader = jsonReaderFactory.create("\"abc\nde\"", strictness);
      String result = consumer.consume(jsonReader);
      if (!isConsumerSkipping) {
        assertEquals("abc\nde", result);
      }
      // Has incremented line number
      assertTrue(jsonReader.locationString().startsWith(" at line 2 column 4 "));
    }

    // Control char (rejected)
    for (Strictness strictness : new Strictness[] {Strictness.STRICT}) {
      for (String content : new String[] {"\0", "\n"}) {
        JsonReader jsonReader = jsonReaderFactory.create('"' + content + '"', strictness);
        var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
        assertTrue(e.getMessage().startsWith("Unescaped control characters (\\u0000-\\u001F) are not allowed in strict mode "));
      }
    }

    // Escapes
    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader =
          jsonReaderFactory.create(
              "\"\\t \\b \\n \\r \\f \\\" \\\\ \\/ \\u1234 \\u5678 \\u90ab \\ucdef"
                  + " \\u09AB \\uCDEF \\uaBcD \\uEf10 \\\\u1234\"",
              strictness);
      String result = consumer.consume(jsonReader);
      if (!isConsumerSkipping) {
        assertEquals("\t \b \n \r \f \" \\ / \u1234 \u5678 \u90AB \uCDEF"
                    + " \u09AB \uCDEF \uABCD \uEF10 \\u1234", result);
      }
    }

    // Escape incomplete
    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader = jsonReaderFactory.create("\"\\", strictness, false);
      var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
      assertTrue(e.getMessage().startsWith("Unterminated escape sequence "));
    }

    // Escape incomplete string
    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader = jsonReaderFactory.create("\"\\\"", strictness, false);
      var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
      assertTrue(e.getMessage().startsWith("Unterminated string "));
    }

    // Escape unknown
    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader = jsonReaderFactory.create("\"\\x\"", strictness);
      var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
      assertTrue(e.getMessage().startsWith("Invalid escape sequence "));
    }

    // Escape incomplete Unicode
    for (Strictness strictness : Strictness.values()) {
      for (String content : new String[] {"\\u", "\\u1", "\\u12"}) {
        JsonReader jsonReader = jsonReaderFactory.create('"' + content + '"', strictness, false);
        var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
        assertTrue(e.getMessage().startsWith("Unterminated escape sequence "));
      }
    }

    // Escape malformed Unicode
    for (Strictness strictness : Strictness.values()) {
      for (String[] data :
          new String[][] {
            {"\\u123", "Malformed Unicode escape \\u123\" "},
            {"\\u123g", "Malformed Unicode escape \\u123g "},
            {"\\u123G", "Malformed Unicode escape \\u123G "},
            {"\\u123X", "Malformed Unicode escape \\u123X "},
            {"\\U1234", "Invalid escape sequence "},
            {"\\uu1234", "Malformed Unicode escape \\uu123 "},
            // Arabic digits for 1234
            {"\\u123\u0664", "Malformed Unicode escape \\u123\u0664 "},
            {
              "\\u\u0661\u0662\u0663\u0664", "Malformed Unicode escape \\u\u0661\u0662\u0663\u0664 "
            },
            // Fullwidth 'A' (accepted by `Character#digit`, but not allowed by JSON)
            {"\\u123\uFF21", "Malformed Unicode escape \\u123\uFF21 "},
            {
              "\\u\uFF21\uFF21\uFF21\uFF21", "Malformed Unicode escape \\u\uFF21\uFF21\uFF21\uFF21 "
            },
          }) {
        String json = '"' + data[0] + '"';
        String expectedExceptionMessage = data[1];
        JsonReader jsonReader = jsonReaderFactory.create(json, strictness);
        var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
        assertTrue(e.getMessage().startsWith(expectedExceptionMessage));
      }
    }

    // Additional escapes
    for (String[] data :
        new String[][] {
          {"a\\\nb", "a\nb", "Cannot escape a newline character in strict mode "},
          {"\\'", "'", "Invalid escaped character \"'\" in strict mode "}
        }) {
      String json = '"' + data[0] + '"';
      String expectedRead = data[1];
      String expectedExceptionMessage = data[2];

      // (allowed)
      for (Strictness strictness :
          new Strictness[] {Strictness.LENIENT, Strictness.LEGACY_STRICT}) {
        JsonReader jsonReader = jsonReaderFactory.create(json, strictness);
        String result = consumer.consume(jsonReader);
        if (!isConsumerSkipping) {
          assertEquals(expectedRead, result);
        }
      }

      // (rejected)
      for (Strictness strictness : new Strictness[] {Strictness.STRICT}) {
        JsonReader jsonReader = jsonReaderFactory.create(json, strictness);
        var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
        assertTrue(e.getMessage().startsWith(expectedExceptionMessage));
      }
    }

    // Escaped line break (allowed)
    for (Strictness strictness : new Strictness[] {Strictness.LENIENT, Strictness.LEGACY_STRICT}) {
      JsonReader jsonReader = jsonReaderFactory.create("\"abc\\\nde\"", strictness);
      String result = consumer.consume(jsonReader);
      if (!isConsumerSkipping) {
        assertEquals("abc\nde", result);
      }
      // Has incremented line number
      assertTrue(jsonReader.locationString().startsWith(" at line 2 column 4 "));
    }

    // Surrogate escaped
    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader = jsonReaderFactory.create("\"\\uD834\\uDD1E\"", strictness);
      String result = consumer.consume(jsonReader);
      if (!isConsumerSkipping) {
        assertEquals("\uD834\uDD1E", result);
      }
    }

    // Surrogate unescaped
    for (Strictness strictness : Strictness.values()) {
      JsonReader jsonReader = jsonReaderFactory.create("\"\uD834\uDD1E\"", strictness);
      String result = consumer.consume(jsonReader);
      if (!isConsumerSkipping) {
        assertEquals("\uD834\uDD1E", result);
      }
    }

    // Malformed escaped surrogates
    for (String[] data :
        new String[][] {
          // unpaired high
          {"\\uD834", "\uD834", "Expected Unicode escape for low surrogate char "},
          // unpaired low
          {"\\uDD1E", "\uDD1E", "Unpaired low surrogate char "},
          // high, high
          {"\\uD834\\uD834", "\uD834\uD834", "Expected Unicode escape for low surrogate char "},
          // low, low
          {"\\uDD1E\\uDD1E", "\uDD1E\uDD1E", "Unpaired low surrogate char "},
          // high, other
          {"\\uD834\\u1234", "\uD834\u1234", "Expected Unicode escape for low surrogate char "},
          {"\\uD834\\n", "\uD834\n", "Expected Unicode escape for low surrogate char "},
          {"\\uD834\\nDD1E", "\uD834\nDD1E", "Expected Unicode escape for low surrogate char "},
          {"\\uD834a", "\uD834a", "Expected Unicode escape for low surrogate char "},
          {"\\uD834abcdefgh", "\uD834abcdefgh", "Expected Unicode escape for low surrogate char "},
          // other, low
          {"\\u1234\\uDD1E", "\u1234\uDD1E", "Unpaired low surrogate char "},
        }) {
      String json = '"' + data[0] + '"';
      String expectedRead = data[1];
      String expectedExceptionMessage = data[2];

      // (allowed)
      for (Strictness strictness :
          new Strictness[] {Strictness.LENIENT, Strictness.LEGACY_STRICT}) {
        JsonReader jsonReader = jsonReaderFactory.create(json, strictness);
        String result = consumer.consume(jsonReader);
        if (!isConsumerSkipping) {
          assertEquals(expectedRead, result);
        }
      }

      // (rejected)
      for (Strictness strictness : new Strictness[] {Strictness.STRICT}) {
        JsonReader jsonReader = jsonReaderFactory.create(json, strictness);
        var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
        assertTrue(e.getMessage().startsWith(expectedExceptionMessage));
      }
    }

    // Malformed unescaped surrogates
    for (String[] data :
        new String[][] {
          // unpaired high
          {"\uD834", "\uD834", "Expected low surrogate char "},
          // unpaired low
          {"\uDD1E", "\uDD1E", "Unpaired low surrogate char "},
          // high, high
          {"\uD834\uD834", "\uD834\uD834", "Expected low surrogate char "},
          // low, low
          {"\uDD1E\uDD1E", "\uDD1E\uDD1E", "Unpaired low surrogate char "},
          // high, other
          {"\uD834" + "\\u1234", "\uD834\u1234", "Expected low surrogate char "},
          {"\uD834\\n", "\uD834\n", "Expected low surrogate char "},
          {"\uD834\\nDD1E", "\uD834\nDD1E", "Expected low surrogate char "},
          {"\uD834a", "\uD834a", "Expected low surrogate char "},
          {"\uD834abcdefgh", "\uD834abcdefgh", "Expected low surrogate char "},
          // other, low
          {"\\u1234\uDD1E", "\u1234\uDD1E", "Unpaired low surrogate char "},
          // high (escaped), low (unescaped)
          {"\\uD834\uDD1E", "\uD834\uDD1E", "Expected Unicode escape for low surrogate char "},
          // high (unescaped), low (escaped)
          {"\uD834" + "\\uDD1E", "\uD834\uDD1E", "Expected low surrogate char "},
        }) {
      String json = '"' + data[0] + '"';
      String expectedRead = data[1];
      String expectedExceptionMessage = data[2];

      // (allowed)
      for (Strictness strictness :
          new Strictness[] {Strictness.LENIENT, Strictness.LEGACY_STRICT}) {
        JsonReader jsonReader = jsonReaderFactory.create(json, strictness);
        String result = consumer.consume(jsonReader);
        if (!isConsumerSkipping) {
          assertEquals(expectedRead, result);
        }
      }

      // (rejected)
      for (Strictness strictness : new Strictness[] {Strictness.STRICT}) {
        JsonReader jsonReader = jsonReaderFactory.create(json, strictness);
        var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
        assertTrue(e.getMessage().startsWith(expectedExceptionMessage));
      }
    }

    // Unquoted strings
    for (String[] data :
        new String[][] {
          {
            "unquoted",
            "unquoted",
            "Use JsonReader.setStrictness(Strictness.LENIENT) to accept malformed JSON "
          }
        }) {
      String json = data[0];
      String expectedRead = data[1];
      String expectedExceptionMessage = data[2];

      // (allowed)
      for (Strictness strictness : new Strictness[] {Strictness.LENIENT}) {
        JsonReader jsonReader = jsonReaderFactory.create(json, strictness);
        String result = consumer.consume(jsonReader);
        if (!isConsumerSkipping) {
          assertEquals(expectedRead, result);
        }
      }

      // (rejected)
      for (Strictness strictness : new Strictness[] {Strictness.LEGACY_STRICT, Strictness.STRICT}) {
        JsonReader jsonReader = jsonReaderFactory.create(json, strictness);
        var e = assertThrows(MalformedJsonException.class, () -> consumer.consume(jsonReader));
        assertTrue(e.getMessage().startsWith(expectedExceptionMessage));
      }
    }
  }

  /** Tests {@link JsonReader#nextString()} */
  @Test
  public void testString() throws IOException {
    testJsonStringReading(
        (jsonStringValue, strictness, appendSuffix) -> {
          JsonReader jsonReader = new JsonReader(new ChunkLimitingReader(jsonStringValue, 1));
          jsonReader.setStrictness(strictness);
          return jsonReader;
        },
        JsonReader::nextString,
        false);
  }

  /** Tests {@link JsonReader#nextName()} */
  @Test
  public void testNextName() throws IOException {
    testJsonStringReading(
        (jsonStringValue, strictness, appendSuffix) -> {
          String json = "{" + jsonStringValue;
          if (appendSuffix) {
            json += ":1}";
          }
          JsonReader jsonReader = new JsonReader(new ChunkLimitingReader(json, 1));
          jsonReader.setStrictness(strictness);
          jsonReader.beginObject();
          return jsonReader;
        },
        JsonReader::nextName,
        false);
  }

  /** Tests {@link JsonReader#skipValue()} */
  @Test
  public void testSkipValue() throws IOException {
    testJsonStringReading(
        (jsonStringValue, strictness, appendSuffix) -> {
          JsonReader jsonReader = new JsonReader(new ChunkLimitingReader(jsonStringValue, 1));
          jsonReader.setStrictness(strictness);
          return jsonReader;
        },
        jsonReader -> {
          jsonReader.skipValue();
          return null;
        },
        true);
  }

  /** Tests {@link JsonReader#skipValue()} for an object member name */
  @Test
  public void testSkipValue_Name() throws IOException {
    testJsonStringReading(
        (jsonStringValue, strictness, appendSuffix) -> {
          String json = "{" + jsonStringValue;
          if (appendSuffix) {
            json += ":1}";
          }
          JsonReader jsonReader = new JsonReader(new ChunkLimitingReader(json, 1));
          jsonReader.setStrictness(strictness);
          jsonReader.beginObject();
          return jsonReader;
        },
        jsonReader -> {
          jsonReader.skipValue();
          return null;
        },
        true);
  }
}
