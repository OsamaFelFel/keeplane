// Changed for the Keeplane benchmark: method bodies and private members removed.
package com.google.gson.internal;

import java.math.BigDecimal;
import java.math.BigInteger;

/**
 * This class enforces limits on numbers parsed from JSON to avoid potential performance problems
 * when extremely large numbers are used.
 */
public final class NumberLimits {

  public static BigDecimal parseBigDecimal(String s) throws NumberFormatException { throw new UnsupportedOperationException(); }

  public static BigInteger parseBigInteger(String s) throws NumberFormatException { throw new UnsupportedOperationException(); }
}
