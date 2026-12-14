/*
 * Copyright (C) 2010 The Android Open Source Project
 * Copyright (C) 2012 Google Inc.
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
// Changed for the Keeplane benchmark: method bodies and private members removed.

package com.google.gson.internal;

import java.io.IOException;
import java.io.InvalidObjectException;
import java.io.ObjectInputStream;
import java.io.ObjectStreamException;
import java.io.Serializable;
import java.util.AbstractMap;
import java.util.AbstractSet;
import java.util.Comparator;
import java.util.ConcurrentModificationException;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.NoSuchElementException;
import java.util.Objects;
import java.util.Set;

/**
 * A map of comparable keys to values. Unlike {@code TreeMap}, this class uses insertion order for
 * iteration order. Comparison order is only used as an optimization for efficient insertion and
 * removal.
 *
 * <p>This implementation was derived from Android 4.1's TreeMap class.
 */
@SuppressWarnings("serial") // ignore warning about missing serialVersionUID
public final class LinkedTreeMap<K, V> extends AbstractMap<K, V> implements Serializable {
  int size = 0;
  int modCount = 0;

  /**
   * Create a natural order, empty tree map whose keys must be mutually comparable and non-null, and
   * whose values can be {@code null}.
   */
  public LinkedTreeMap() { throw new UnsupportedOperationException(); }

  /**
   * Create a natural order, empty tree map whose keys must be mutually comparable and non-null.
   *
   * @param allowNullValues whether {@code null} is allowed as entry value
   */
  public LinkedTreeMap(boolean allowNullValues) { throw new UnsupportedOperationException(); }

  /**
   * Create a tree map ordered by {@code comparator}. This map's keys may only be null if {@code
   * comparator} permits.
   *
   * @param comparator the comparator to order elements with, or {@code null} to use the natural
   *     ordering.
   * @param allowNullValues whether {@code null} is allowed as entry value
   */
  public LinkedTreeMap(Comparator<? super K> comparator, boolean allowNullValues) { throw new UnsupportedOperationException(); }

  @Override
  public int size() { throw new UnsupportedOperationException(); }

  @Override
  public V get(Object key) { throw new UnsupportedOperationException(); }

  @Override
  public boolean containsKey(Object key) { throw new UnsupportedOperationException(); }

  @Override
  public V put(K key, V value) { throw new UnsupportedOperationException(); }

  @Override
  public void clear() { throw new UnsupportedOperationException(); }

  @Override
  public V remove(Object key) { throw new UnsupportedOperationException(); }

  /**
   * Returns the node at or adjacent to the given key, creating it if requested.
   *
   * @throws ClassCastException if {@code key} and the tree's keys aren't mutually comparable.
   */
  Node<K, V> find(K key, boolean create) { throw new UnsupportedOperationException(); }

  @SuppressWarnings("unchecked")
  Node<K, V> findByObject(Object key) { throw new UnsupportedOperationException(); }

  /**
   * Returns this map's entry that has the same key and value as {@code entry}, or null if this map
   * has no such entry.
   *
   * <p>This method uses the comparator for key equality rather than {@code equals}. If this map's
   * comparator isn't consistent with equals (such as {@code String.CASE_INSENSITIVE_ORDER}), then
   * {@code remove()} and {@code contains()} will violate the collections API.
   */
  Node<K, V> findByEntry(Entry<?, ?> entry) { throw new UnsupportedOperationException(); }

  /**
   * Removes {@code node} from this tree, rearranging the tree's structure as necessary.
   *
   * @param unlink true to also unlink this node from the iteration linked list.
   */
  void removeInternal(Node<K, V> node, boolean unlink) { throw new UnsupportedOperationException(); }

  Node<K, V> removeInternalByKey(Object key) { throw new UnsupportedOperationException(); }

  @Override
  public Set<Entry<K, V>> entrySet() { throw new UnsupportedOperationException(); }

  @Override
  public Set<K> keySet() { throw new UnsupportedOperationException(); }

  static final class Node<K, V> implements Entry<K, V> {

    /** Create the header entry */
    Node(boolean allowNullValue) { throw new UnsupportedOperationException(); }

    /** Create a regular entry */
    Node(boolean allowNullValue, Node<K, V> parent, K key, Node<K, V> next, Node<K, V> prev) { throw new UnsupportedOperationException(); }

    @Override
    public K getKey() { throw new UnsupportedOperationException(); }

    @Override
    public V getValue() { throw new UnsupportedOperationException(); }

    @Override
    public V setValue(V value) { throw new UnsupportedOperationException(); }

    @Override
    public boolean equals(Object o) { throw new UnsupportedOperationException(); }

    @Override
    public int hashCode() { throw new UnsupportedOperationException(); }

    @Override
    public String toString() { throw new UnsupportedOperationException(); }

    /** Returns the first node in this subtree. */
    public Node<K, V> first() { throw new UnsupportedOperationException(); }

    /** Returns the last node in this subtree. */
    public Node<K, V> last() { throw new UnsupportedOperationException(); }
  }

  class EntrySet extends AbstractSet<Entry<K, V>> {
    @Override
    public int size() { throw new UnsupportedOperationException(); }

    @Override
    public Iterator<Entry<K, V>> iterator() { throw new UnsupportedOperationException(); }

    @Override
    public boolean contains(Object o) { throw new UnsupportedOperationException(); }

    @Override
    public boolean remove(Object o) { throw new UnsupportedOperationException(); }

    @Override
    public void clear() { throw new UnsupportedOperationException(); }
  }

  final class KeySet extends AbstractSet<K> {
    @Override
    public int size() { throw new UnsupportedOperationException(); }

    @Override
    public Iterator<K> iterator() { throw new UnsupportedOperationException(); }

    @Override
    public boolean contains(Object o) { throw new UnsupportedOperationException(); }

    @Override
    public boolean remove(Object key) { throw new UnsupportedOperationException(); }

    @Override
    public void clear() { throw new UnsupportedOperationException(); }
  }
}
