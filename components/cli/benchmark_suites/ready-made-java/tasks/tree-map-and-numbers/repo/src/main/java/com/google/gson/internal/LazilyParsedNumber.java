/*
 * Copyright (C) 2011 Google Inc.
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
// Changed for the Keeplane benchmark: method bodies and private members removed.
package com.google.gson.internal;

import java.io.IOException;
import java.io.InvalidObjectException;
import java.io.ObjectInputStream;
import java.math.BigDecimal;

/**
 * This class holds a number value that is lazily converted to a specific number type
 *
 * @author Inderjeet Singh
 */
@SuppressWarnings("serial") // ignore warning about missing serialVersionUID
public final class LazilyParsedNumber extends Number implements Comparable<LazilyParsedNumber> {

  public LazilyParsedNumber(String value, boolean guaranteedValidJsonNumber) { throw new UnsupportedOperationException(); }

  /**
   * @param value must not be null
   */
  public LazilyParsedNumber(String value) { throw new UnsupportedOperationException(); }

  /**
   * Returns whether the number value returned by {@link #toString()} is guaranteed to be a valid
   * JSON number. {@code false} if this cannot be guaranteed.
   */
  public boolean isGuaranteedValidJsonNumber() { throw new UnsupportedOperationException(); }

  @Override
  public int intValue() { throw new UnsupportedOperationException(); }

  @Override
  public long longValue() { throw new UnsupportedOperationException(); }

  @Override
  public float floatValue() { throw new UnsupportedOperationException(); }

  @Override
  public double doubleValue() { throw new UnsupportedOperationException(); }

  @Override
  public String toString() { throw new UnsupportedOperationException(); }

  /**
   * Compares this LazilyParsedNumber with the specified LazilyParsedNumber. The comparison is
   * lexicographical, based on the string values of the two numbers, so it does not in general
   * correspond to numeric comparison. For numeric comparison, call {@link #asBigDecimal()} on both
   * numbers and compare the results.
   */
  @Override
  public int compareTo(LazilyParsedNumber other) { throw new UnsupportedOperationException(); }

  @Override
  public int hashCode() { throw new UnsupportedOperationException(); }

  @Override
  public boolean equals(Object obj) { throw new UnsupportedOperationException(); }
}
