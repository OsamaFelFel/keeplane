/*
 * Copyright (C) 2008 Google Inc.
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
import com.google.gson.common.MoreAsserts;
import com.google.gson.internal.LazilyParsedNumber;
import java.math.BigDecimal;
import java.math.BigInteger;
import org.junit.jupiter.api.Test;

/**
 * Unit test for the {@link JsonPrimitive} class.
 *
 * @author Joel Leitch
 */
public class JsonPrimitiveTest {

  @SuppressWarnings("unused")
  @Test
  public void testNulls() {
    assertThrows(NullPointerException.class, () -> new JsonPrimitive((Boolean) null));
    assertThrows(NullPointerException.class, () -> new JsonPrimitive((Number) null));
    assertThrows(NullPointerException.class, () -> new JsonPrimitive((String) null));
    assertThrows(NullPointerException.class, () -> new JsonPrimitive((Character) null));
  }

  @Test
  public void testBoolean() {
    JsonPrimitive json = new JsonPrimitive(true);

    assertTrue(json.isBoolean());
    assertTrue(json.getAsBoolean());

    // Extra support for booleans
    json = new JsonPrimitive(1);
    assertFalse(json.getAsBoolean());

    json = new JsonPrimitive("1");
    assertFalse(json.getAsBoolean());

    json = new JsonPrimitive("true");
    assertTrue(json.getAsBoolean());

    json = new JsonPrimitive("TrUe");
    assertTrue(json.getAsBoolean());

    json = new JsonPrimitive("1.3");
    assertFalse(json.getAsBoolean());
  }

  @Test
  public void testBooleanConstantsAndOf() {
    assertTrue(JsonPrimitive.TRUE.isBoolean());
    assertTrue(JsonPrimitive.TRUE.getAsBoolean());
    MoreAsserts.assertEqualsAndHashCode(JsonPrimitive.TRUE, new JsonPrimitive(true));

    assertTrue(JsonPrimitive.FALSE.isBoolean());
    assertFalse(JsonPrimitive.FALSE.getAsBoolean());
    MoreAsserts.assertEqualsAndHashCode(JsonPrimitive.FALSE, new JsonPrimitive(false));

    assertSame(JsonPrimitive.TRUE, JsonPrimitive.of(true));
    assertSame(JsonPrimitive.FALSE, JsonPrimitive.of(false));

    assertSame(JsonPrimitive.TRUE, JsonParser.parseString("true"));
    assertSame(JsonPrimitive.FALSE, JsonParser.parseString("false"));

    JsonObject jsonObject = new JsonObject();
    jsonObject.addProperty("t", true);
    jsonObject.addProperty("f", false);
    assertSame(JsonPrimitive.TRUE, jsonObject.get("t"));
    assertSame(JsonPrimitive.FALSE, jsonObject.get("f"));

    JsonArray jsonArray = new JsonArray();
    jsonArray.add(true);
    jsonArray.add(false);
    assertSame(JsonPrimitive.TRUE, jsonArray.get(0));
    assertSame(JsonPrimitive.FALSE, jsonArray.get(1));
  }

  @Test
  public void testParsingStringAsBoolean() {
    JsonPrimitive json = new JsonPrimitive("true");

    assertFalse(json.isBoolean());
    assertTrue(json.getAsBoolean());
  }

  @Test
  public void testParsingStringAsNumber() {
    JsonPrimitive json = new JsonPrimitive("1");

    assertFalse(json.isNumber());
    assertEquals(1.0, json.getAsDouble());
    assertEquals(1F, json.getAsFloat());
    assertEquals(1, json.getAsInt());
    assertEquals(1L, json.getAsLong());
    assertEquals((short) 1, json.getAsShort());
    assertEquals((byte) 1, json.getAsByte());
    assertEquals(new BigInteger("1"), json.getAsBigInteger());
    assertEquals(new BigDecimal("1"), json.getAsBigDecimal());
  }

  @Test
  public void testAsNumber_Boolean() {
    JsonPrimitive json = new JsonPrimitive(true);
    var e = assertThrows(UnsupportedOperationException.class, () -> json.getAsNumber());
    assertEquals("Primitive is neither a number nor a string", e.getMessage());
  }

  @SuppressWarnings("deprecation")
  @Test
  public void testStringsAndChar() {
    JsonPrimitive json = new JsonPrimitive("abc");
    assertTrue(json.isString());
    assertEquals('a', json.getAsCharacter());
    assertEquals("abc", json.getAsString());

    json = new JsonPrimitive('z');
    assertTrue(json.isString());
    assertEquals('z', json.getAsCharacter());
    assertEquals("z", json.getAsString());

    json = new JsonPrimitive(true);
    assertEquals("true", json.getAsString());

    JsonPrimitive emptyString = new JsonPrimitive("");
    assertEquals("", emptyString.getAsString());

    var e = assertThrows(UnsupportedOperationException.class, () -> emptyString.getAsCharacter());
    assertEquals("String value is empty", e.getMessage());
  }

  @Test
  public void testExponential() {
    JsonPrimitive json = new JsonPrimitive("1E+7");

    assertEquals(new BigDecimal("1E+7"), json.getAsBigDecimal());
    assertEquals(1E+7, json.getAsDouble());

    // Integers can not handle exponents like this
    assertThrows(NumberFormatException.class, () -> json.getAsInt());
  }

  @Test
  public void testBigDecimalNumericConversion() {
    BigDecimal bigDecimal = new BigDecimal(10);
    JsonPrimitive json = new JsonPrimitive(bigDecimal);
    assertSame(bigDecimal, json.getAsBigDecimal());

    json = new JsonPrimitive(10);
    assertEquals(new BigDecimal(10), json.getAsBigDecimal());

    json = new JsonPrimitive(1.2);
    assertEquals(new BigDecimal("1.2"), json.getAsBigDecimal());

    json = new JsonPrimitive(new BigInteger(Long.MAX_VALUE + "0"));
    assertEquals(new BigDecimal(Long.MAX_VALUE + "0"), json.getAsBigDecimal());
  }

  @Test
  public void testBigIntegerNumericConversion() {
    BigInteger bigInteger = BigInteger.valueOf(10);
    JsonPrimitive json = new JsonPrimitive(bigInteger);
    assertSame(bigInteger, json.getAsBigInteger());

    bigInteger = new BigInteger(Long.MAX_VALUE + "0");
    json = new JsonPrimitive(bigInteger);
    assertSame(bigInteger, json.getAsBigInteger());

    json = new JsonPrimitive(10);
    assertEquals(BigInteger.valueOf(10), json.getAsBigInteger());

    json = new JsonPrimitive(new BigDecimal("10"));
    assertEquals(BigInteger.valueOf(10), json.getAsBigInteger());

    json = new JsonPrimitive(new BigDecimal(Long.MAX_VALUE + "0"));
    assertEquals(new BigInteger(Long.MAX_VALUE + "0"), json.getAsBigInteger());

    JsonPrimitive unsupportedDouble = new JsonPrimitive(1.0);
    assertThrows(NumberFormatException.class, () -> unsupportedDouble.getAsBigInteger());

    JsonPrimitive unsupportedBigDecimal1 = new JsonPrimitive(new BigDecimal("1.1"));
    var e =
        assertThrows(NumberFormatException.class, () -> unsupportedBigDecimal1.getAsBigInteger());
    assertEquals("Invalid BigInteger: 1.1", e.getMessage());

    // Any non-integer BigDecimal (scale != 0) is rejected, even if it could be losslessly converted
    // to BigInteger
    JsonPrimitive unsupportedBigDecimal2 = new JsonPrimitive(new BigDecimal("1.0"));
    e = assertThrows(NumberFormatException.class, () -> unsupportedBigDecimal2.getAsBigInteger());
    assertEquals("Invalid BigInteger: 1.0", e.getMessage());
  }

  @Test
  public void testByteEqualsShort() {
    JsonPrimitive p1 = new JsonPrimitive((byte) 10);
    JsonPrimitive p2 = new JsonPrimitive((short) 10);
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testByteEqualsInteger() {
    JsonPrimitive p1 = new JsonPrimitive((byte) 10);
    JsonPrimitive p2 = new JsonPrimitive(10);
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testByteEqualsLong() {
    JsonPrimitive p1 = new JsonPrimitive((byte) 10);
    JsonPrimitive p2 = new JsonPrimitive(10L);
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testByteEqualsBigInteger() {
    JsonPrimitive p1 = new JsonPrimitive((byte) 10);
    JsonPrimitive p2 = new JsonPrimitive(new BigInteger("10"));
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testShortEqualsInteger() {
    JsonPrimitive p1 = new JsonPrimitive((short) 10);
    JsonPrimitive p2 = new JsonPrimitive(10);
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testShortEqualsLong() {
    JsonPrimitive p1 = new JsonPrimitive((short) 10);
    JsonPrimitive p2 = new JsonPrimitive(10L);
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testShortEqualsBigInteger() {
    JsonPrimitive p1 = new JsonPrimitive((short) 10);
    JsonPrimitive p2 = new JsonPrimitive(new BigInteger("10"));
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testIntegerEqualsLong() {
    JsonPrimitive p1 = new JsonPrimitive(10);
    JsonPrimitive p2 = new JsonPrimitive(10L);
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testIntegerEqualsBigInteger() {
    JsonPrimitive p1 = new JsonPrimitive(10);
    JsonPrimitive p2 = new JsonPrimitive(new BigInteger("10"));
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testLongEqualsBigInteger() {
    JsonPrimitive p1 = new JsonPrimitive(10L);
    JsonPrimitive p2 = new JsonPrimitive(new BigInteger("10"));
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testFloatEqualsDouble() {
    JsonPrimitive p1 = new JsonPrimitive(10.25F);
    JsonPrimitive p2 = new JsonPrimitive(10.25D);
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testFloatEqualsBigDecimal() {
    JsonPrimitive p1 = new JsonPrimitive(10.25F);
    JsonPrimitive p2 = new JsonPrimitive(new BigDecimal("10.25"));
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testDoubleEqualsBigDecimal() {
    JsonPrimitive p1 = new JsonPrimitive(10.25D);
    JsonPrimitive p2 = new JsonPrimitive(new BigDecimal("10.25"));
    assertEquals(p2, p1);
    assertEquals(p2.hashCode(), p1.hashCode());
  }

  @Test
  public void testToString() {
    JsonPrimitive json = new JsonPrimitive("Some\nEscaped\nValue");
    assertEquals("\"Some\\nEscaped\\nValue\"", json.toString());

    json = new JsonPrimitive("");
    assertEquals("\"\"", json.toString());

    json = new JsonPrimitive(new BigDecimal("1.333"));
    assertEquals("1.333", json.toString());

    // Preserves trailing 0
    json = new JsonPrimitive(new BigDecimal("1.0000"));
    assertEquals("1.0000", json.toString());

    json = new JsonPrimitive(Float.NaN);
    assertEquals("NaN", json.toString());

    json = new JsonPrimitive(Double.NEGATIVE_INFINITY);
    assertEquals("-Infinity", json.toString());

    json = new JsonPrimitive('a');
    assertEquals("\"a\"", json.toString());

    json = new JsonPrimitive('\0');
    assertEquals("\"\\u0000\"", json.toString());

    json = new JsonPrimitive(true);
    assertEquals("true", json.toString());
  }

  @Test
  public void testEquals() {
    MoreAsserts.assertEqualsAndHashCode(new JsonPrimitive("A"), new JsonPrimitive("A"));
    MoreAsserts.assertEqualsAndHashCode(new JsonPrimitive(true), new JsonPrimitive(true));
    MoreAsserts.assertEqualsAndHashCode(new JsonPrimitive(5L), new JsonPrimitive(5L));
    MoreAsserts.assertEqualsAndHashCode(new JsonPrimitive('a'), new JsonPrimitive('a'));
    MoreAsserts.assertEqualsAndHashCode(new JsonPrimitive(Float.NaN), new JsonPrimitive(Float.NaN));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(Float.NEGATIVE_INFINITY), new JsonPrimitive(Float.NEGATIVE_INFINITY));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(Float.POSITIVE_INFINITY), new JsonPrimitive(Float.POSITIVE_INFINITY));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(Double.NaN), new JsonPrimitive(Double.NaN));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(Double.NEGATIVE_INFINITY), new JsonPrimitive(Double.NEGATIVE_INFINITY));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(Double.POSITIVE_INFINITY), new JsonPrimitive(Double.POSITIVE_INFINITY));
    assertFalse(new JsonPrimitive("a").equals(new JsonPrimitive("b")));
    assertFalse(new JsonPrimitive(true).equals(new JsonPrimitive(false)));
    assertFalse(new JsonPrimitive(0).equals(new JsonPrimitive(1)));
  }

  @Test
  public void testEqualsAcrossTypes() {
    MoreAsserts.assertEqualsAndHashCode(new JsonPrimitive("a"), new JsonPrimitive('a'));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new BigInteger("0")), new JsonPrimitive(0));
    MoreAsserts.assertEqualsAndHashCode(new JsonPrimitive(0), new JsonPrimitive(0L));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new BigDecimal("0")), new JsonPrimitive(0));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(Float.NaN), new JsonPrimitive(Double.NaN));
  }

  /**
   * Regression test for <a href="https://github.com/google/gson/issues/992">issue 992</a>: numbers
   * which {@link JsonPrimitive#equals(Object)} considers equal must have the same hash code, even
   * when they are backed by different {@link Number} classes.
   */
  @Test
  public void testEqualsAndHashCodeAcrossNumberTypes() {
    // The case from issue 992: an integer compared with the corresponding lazily parsed number
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(42), new JsonPrimitive(new LazilyParsedNumber("42")));
    // Round-trip through JSON string representation produces a lazily parsed number
    JsonPrimitive integer = new JsonPrimitive(42);
    JsonPrimitive parsedBack = JsonParser.parseString(integer.toString()).getAsJsonPrimitive();
    MoreAsserts.assertEqualsAndHashCode(integer, parsedBack);

    // Integral and floating point Number classes with the same numeric value
    MoreAsserts.assertEqualsAndHashCode(new JsonPrimitive(42), new JsonPrimitive(42.0));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new BigDecimal("42")), new JsonPrimitive(42));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new BigInteger("42")), new JsonPrimitive(new LazilyParsedNumber("42")));
    // equals considers -0.0 and 0 equal
    MoreAsserts.assertEqualsAndHashCode(new JsonPrimitive(-0.0), new JsonPrimitive(0));
    // equals considers a large long equal to the double it loses precision to
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(9007199254740993L), new JsonPrimitive(9007199254740992.0));
  }

  /**
   * Numbers parsed from JSON are backed by {@link LazilyParsedNumber}. Like two {@link BigDecimal}
   * values, two such numbers should only be equal if their decimal values are equal, and not
   * already if they are converted to the same {@code double} value.
   */
  @Test
  public void testLazilyParsedNumberEquals() {
    // Different integers above 2^53 which are converted to the same double value
    assertNotEquals(JsonParser.parseString("9007199254740992"), JsonParser.parseString("9007199254740993"));
    assertNotEquals(JsonParser.parseString("{\"id\":12345678901234567890}"), JsonParser.parseString("{\"id\":12345678901234567891}"));
    // Different decimal numbers which are converted to the same double value
    assertNotEquals(new JsonPrimitive(new LazilyParsedNumber("0.10000000000000001")), new JsonPrimitive(new LazilyParsedNumber("0.1")));
    // Different numbers outside the double range
    assertNotEquals(new JsonPrimitive(new LazilyParsedNumber("2e400")), new JsonPrimitive(new LazilyParsedNumber("1e400")));
    assertNotEquals(new JsonPrimitive(new BigDecimal("9007199254740992")), new JsonPrimitive(new LazilyParsedNumber("9007199254740993")));

    // Equal numbers with different representations
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new LazilyParsedNumber("1")),
        new JsonPrimitive(new LazilyParsedNumber("1.0")));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new LazilyParsedNumber("100")),
        new JsonPrimitive(new LazilyParsedNumber("1e2")));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new LazilyParsedNumber("-0")),
        new JsonPrimitive(new LazilyParsedNumber("0.0")));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new LazilyParsedNumber("9007199254740993")),
        new JsonPrimitive(new BigDecimal("9007199254740993.00")));
    MoreAsserts.assertEqualsAndHashCode(
        JsonParser.parseString("[1e400]"), JsonParser.parseString("[10E399]"));

    // Values which are not supported by BigDecimal are compared as double
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new LazilyParsedNumber("NaN")),
        new JsonPrimitive(new LazilyParsedNumber("NaN")));
    MoreAsserts.assertEqualsAndHashCode(
        new JsonPrimitive(new LazilyParsedNumber("-Infinity")),
        new JsonPrimitive(new LazilyParsedNumber("-Infinity")));
  }

  @Test
  public void testEqualsIntegerAndBigInteger() {
    JsonPrimitive a = new JsonPrimitive(5L);
    JsonPrimitive b = new JsonPrimitive(new BigInteger("18446744073709551621"));
    assertFalse(a.equals(b), a + " not equals " + b);
  }

  @Test
  public void testEqualsDoesNotEquateStringAndNonStringTypes() {
    assertFalse(new JsonPrimitive("true").equals(new JsonPrimitive(true)));
    assertFalse(new JsonPrimitive("0").equals(new JsonPrimitive(0)));
    assertFalse(new JsonPrimitive("NaN").equals(new JsonPrimitive(Float.NaN)));
  }

  @Test
  public void testDeepCopy() {
    JsonPrimitive a = new JsonPrimitive("a");
    assertSame(a.deepCopy(), a); // Primitives are immutable!
  }

  @Test
  public void testBigDecimalEquals() {
    JsonPrimitive small = new JsonPrimitive(1.0);
    JsonPrimitive large = new JsonPrimitive(2.0);
    assertFalse(small.equals(large));

    BigDecimal doubleMax = BigDecimal.valueOf(Double.MAX_VALUE);
    JsonPrimitive smallDecimal = new JsonPrimitive(doubleMax.add(new BigDecimal("100.0")));
    JsonPrimitive largeDecimal = new JsonPrimitive(doubleMax.add(new BigDecimal("200.0")));
    assertFalse(smallDecimal.equals(largeDecimal));
  }

  @Test
  public void testBigDecimalEqualsZero() {
    assertTrue(new JsonPrimitive(new BigDecimal("0.0"))
                .equals(new JsonPrimitive(new BigDecimal("0.00"))));

    assertTrue(new JsonPrimitive(new BigDecimal("0.00"))
                .equals(new JsonPrimitive(Double.valueOf("0.00"))));
  }

  /**
   * Verifies that {@link JsonPrimitive#equals(Object)} is <i>transitive</i> for {@link BigDecimal},
   * as required by the {@link Object#equals(Object)} documentation.
   */
  @Test
  public void testBigDecimalEqualsTransitive() {
    JsonPrimitive x = new JsonPrimitive(new BigDecimal("0"));
    JsonPrimitive y = new JsonPrimitive(0.0d);
    JsonPrimitive z = new JsonPrimitive(new BigDecimal("0.00"));

    assertTrue(x.equals(y));
    assertTrue(y.equals(z));
    // ... implies
    assertTrue(x.equals(z));
  }

  @Test
  public void testEqualsDoubleNaNAndBigDecimal() {
    assertFalse(new JsonPrimitive(Double.NaN).equals(new JsonPrimitive(new BigDecimal("1.0"))));
  }
}
