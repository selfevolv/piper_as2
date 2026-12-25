// Isolated, paired ROS 2 callback replay. No TF, Nav2 or truth subscription.
#include "slam/pose_graph_manager.h"
#include <sys/resource.h>
#include <iomanip>
int main(int argc,char **argv) {
 if (!getenv("AS2_NAV_BENCH") || std::string(getenv("AS2_NAV_BENCH"))!="1" || argc<2) return 2;
 std::ofstream log(argv[1]);
 log<<std::setprecision(15);
 rclcpp::init(argc,argv);
 auto node=std::make_shared<PoseGraphManager>(rclcpp::NodeOptions());
 double h[5], prev=0, next=0;
 while(std::cin.read((char*)h,sizeof h)){
   for(double v:h)if(!std::isfinite(v))return 3;
   if(h[0]<=prev || h[4]<30 || h[4]>46080 || h[4]!=std::floor(h[4]))return 4;
   prev=h[0];
   auto od=std::make_shared<nav_msgs::msg::Odometry>();
   auto msg=std::make_shared<sensor_msgs::msg::PointCloud2>();
   od->header.frame_id="odom";
   od->header.stamp=rclcpp::Time(int64_t(llround(h[0]*1e9)));
   od->child_frame_id="body";
   auto& p=od->pose.pose;
   p.position.x=h[1];p.position.y=h[2];
   p.orientation.z=sin(h[3]/2);p.orientation.w=cos(h[3]/2);
   pcl::PointCloud<PointType> points;
   std::vector<float> raw(3*size_t(h[4]));
   if(!std::cin.read((char*)raw.data(),raw.size()*4))return 5;
   double c=cos(h[3]),s=sin(h[3]);
   for(size_t i=0;i<raw.size();i+=3){
     points.emplace_back(h[1]+c*raw[i]-s*raw[i+1],h[2]+s*raw[i]+c*raw[i+1],raw[i+2],0);
   }
   pcl::toROSMsg(points,*msg);msg->header=od->header;
   node->callbackNode(od,msg);
   if(prev>=next){
     node->detectLoopClosureByNNSearch();
     while(!node->loop_idx_pair_queue_.empty())node->performRegistration();
     next=prev+.5;
   }
   struct rusage r{};getrusage(RUSAGE_SELF,&r);
   log<<"frame "<<h[0]<<" "<<node->keyframes_.size()<<" "<<r.ru_maxrss<<std::endl;
 }
 if(!std::cin.eof()||std::cin.gcount())return 6;
 log<<"pending "<<node->loop_closure_added_<<"\n";
 for(auto& k:node->keyframes_){
   auto& t=k.pose_corrected_;
   log<<"pose "<<k.timestamp_<<" "<<t(0,3)<<" "<<t(1,3)<<" "<<atan2(t(1,0),t(0,0))<<" "<<t(2,3)<<" "<<t(2,2)<<"\n";
 }
 node.reset();rclcpp::shutdown();
 log<<"closed"<<std::endl;
}