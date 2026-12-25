#pragma once
#include <pcl/conversions.h>
#include <pcl/point_types.h>
#include <sensor_msgs/msg/point_cloud2.hpp>

// Narrow conversion boundary for the two cloud types used in Hesai FAST-LIO.
namespace pcl {
template<class To, class From> void copy_layout(To &to, const From &from) {
  to.width = from.width;
  to.height = from.height;
  to.is_dense = from.is_dense;
  to.is_bigendian = from.is_bigendian;
  to.point_step = from.point_step;
  to.row_step = from.row_step;
  to.fields.resize(from.fields.size());
  for (size_t i = 0; i < from.fields.size(); ++i) {
    to.fields[i].name = from.fields[i].name;
    to.fields[i].offset = from.fields[i].offset;
    to.fields[i].datatype = from.fields[i].datatype;
    to.fields[i].count = from.fields[i].count;
  }
}

template<class T>
void fromROSMsg(const sensor_msgs::msg::PointCloud2 &msg, PointCloud<T> &cloud) {
  PCLPointCloud2 raw;
  copy_layout(raw, msg);
  raw.header.frame_id = msg.header.frame_id;
  raw.header.stamp = msg.header.stamp.sec * 1000000ULL + msg.header.stamp.nanosec / 1000;
  raw.data = msg.data;
  fromPCLPointCloud2(raw, cloud);
}

template<class T>
void toROSMsg(const PointCloud<T> &cloud, sensor_msgs::msg::PointCloud2 &msg) {
  PCLPointCloud2 raw;
  toPCLPointCloud2(cloud, raw);
  copy_layout(msg, raw);
  msg.header.frame_id = raw.header.frame_id;
  msg.header.stamp.sec = raw.header.stamp / 1000000;
  msg.header.stamp.nanosec = raw.header.stamp % 1000000 * 1000;
  msg.data.swap(raw.data);
}
}
