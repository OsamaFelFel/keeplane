/*
 * Copyright (C) 2014 Google Inc.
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

package com.google.gson.internal;



import static org.junit.jupiter.api.Assertions.*;
import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.lang.reflect.ParameterizedType;
import java.lang.reflect.Type;
import java.util.List;
import java.util.Properties;
import org.junit.jupiter.api.Test;

@SuppressWarnings("ClassNamedLikeTypeParameter") // for dummy classes A, B, ...
public final class GsonTypesTest {
  @Test
  public void testWildcardBoundsInvalid() {
    String expectedMessage = "Primitive type is not allowed";
    IllegalArgumentException e =
        assertThrows(IllegalArgumentException.class, () -> GsonTypes.subtypeOf(int.class));
    assertEquals(expectedMessage, e.getMessage());

    e = assertThrows(IllegalArgumentException.class, () -> GsonTypes.supertypeOf(int.class));
    assertEquals(expectedMessage, e.getMessage());
  }

  @Test
  public void testNewParameterizedTypeWithoutOwner() throws Exception {
    // List<A>. List is a top-level class
    ParameterizedType type = GsonTypes.newParameterizedTypeWithOwner(null, List.class, A.class);
    assertNull(type.getOwnerType());
    assertEquals(List.class, type.getRawType());
    assertEquals(java.util.List.of(A.class), java.util.Arrays.asList(type.getActualTypeArguments()));

    // A<B>. A is a static inner class.
    type = GsonTypes.newParameterizedTypeWithOwner(null, A.class, B.class);
    assertEquals(B.class, getFirstTypeArgument(type));

    IllegalArgumentException e =
        assertThrows(
            IllegalArgumentException.class,
            // NonStaticInner<A> is not allowed without owner
            () -> GsonTypes.newParameterizedTypeWithOwner(null, NonStaticInner.class, A.class));
    assertEquals("Must specify owner type for " + NonStaticInner.class, e.getMessage());

    type =
        GsonTypes.newParameterizedTypeWithOwner(GsonTypesTest.class, NonStaticInner.class, A.class);
    assertEquals(GsonTypesTest.class, type.getOwnerType());
    assertEquals(NonStaticInner.class, type.getRawType());
    assertEquals(java.util.List.of(A.class), java.util.Arrays.asList(type.getActualTypeArguments()));

    final class D {}

    // D<A> is allowed since D has no owner type
    type = GsonTypes.newParameterizedTypeWithOwner(null, D.class, A.class);
    assertNull(type.getOwnerType());
    assertEquals(D.class, type.getRawType());
    assertEquals(java.util.List.of(A.class), java.util.Arrays.asList(type.getActualTypeArguments()));

    // A<D> is allowed.
    type = GsonTypes.newParameterizedTypeWithOwner(null, A.class, D.class);
    assertEquals(D.class, getFirstTypeArgument(type));
  }

  @Test
  public void testGetFirstTypeArgument() throws Exception {
    assertNull(getFirstTypeArgument(A.class));

    Type type = GsonTypes.newParameterizedTypeWithOwner(null, A.class, B.class, C.class);
    assertEquals(B.class, getFirstTypeArgument(type));
  }

  private static final class A {}

  private static final class B {}

  private static final class C {}

  @SuppressWarnings({"ClassCanBeStatic", "UnusedTypeParameter"})
  private final class NonStaticInner<T> {}

  /**
   * Given a parameterized type {@code A<B, C>}, returns B. If the specified type is not a generic
   * type, returns null.
   */
  public static Type getFirstTypeArgument(Type type) throws Exception {
    if (!(type instanceof ParameterizedType)) {
      return null;
    }
    ParameterizedType ptype = (ParameterizedType) type;
    Type[] actualTypeArguments = ptype.getActualTypeArguments();
    if (actualTypeArguments.length == 0) {
      return null;
    }
    return GsonTypes.canonicalize(actualTypeArguments[0]);
  }

  @Test
  public void testEqualsOnMethodTypeVariables() throws Exception {
    Method m1 = TypeVariableTest.class.getDeclaredMethod("method");
    Method m2 = TypeVariableTest.class.getDeclaredMethod("method");

    Type rt1 = m1.getGenericReturnType();
    Type rt2 = m2.getGenericReturnType();

    assertTrue(GsonTypes.equals(rt1, rt2));
  }

  @Test
  public void testEqualsOnConstructorParameterTypeVariables() throws Exception {
    Constructor<TypeVariableTest> c1 = TypeVariableTest.class.getDeclaredConstructor(Object.class);
    Constructor<TypeVariableTest> c2 = TypeVariableTest.class.getDeclaredConstructor(Object.class);

    Type rt1 = c1.getGenericParameterTypes()[0];
    Type rt2 = c2.getGenericParameterTypes()[0];

    assertTrue(GsonTypes.equals(rt1, rt2));
  }

  private static final class TypeVariableTest {

    @SuppressWarnings("unused")
    <T> TypeVariableTest(T parameter) {}

    @SuppressWarnings({"unused", "TypeParameterUnusedInFormals"})
    <T> T method() {
      return null;
    }
  }

  @Test
  public void testGetMapKeyAndValueTypesForPropertiesSubclass() throws Exception {
    class CustomProperties extends Properties {
      private static final long serialVersionUID = 4112578634029874840L;
    }

    Type[] types = GsonTypes.getMapKeyAndValueTypes(CustomProperties.class, CustomProperties.class);

    assertEquals(String.class, types[0]);
    assertEquals(String.class, types[1]);
  }
}
